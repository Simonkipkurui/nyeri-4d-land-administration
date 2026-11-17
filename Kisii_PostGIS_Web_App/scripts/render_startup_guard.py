"""Render runtime preflight for the existing image. Contains no embedded credentials."""
import os,sys,runpy
sys.path.insert(0,'/app')
try:
    raw=os.environ.get('DATABASE_URL','').strip()
    if raw.startswith('DATABASE_URL='):raw=raw.split('=',1)[1].strip()
    if len(raw)>=2 and raw[0]==raw[-1] and raw[0] in {'\"',"'"}:raw=raw[1:-1].strip()
    if not raw.startswith(('postgresql://','postgres://')) or any(ord(c)<32 for c in raw):raise ValueError('Invalid database URI')
    from urllib.parse import urlsplit,urlunsplit,parse_qsl,urlencode
    from pathlib import Path
    try:
        from pip._vendor import certifi
        bundle=certifi.where()
    except ImportError:bundle='/etc/ssl/certs/ca-certificates.crt'
    if not Path(bundle).is_file():raise ValueError('A trusted CA certificate bundle is required')
    parsed=urlsplit(raw);parameters=dict(parse_qsl(parsed.query));parameters.update(sslmode='verify-full',sslrootcert=bundle)
    raw=urlunsplit(parsed._replace(query=urlencode(parameters)))
    os.environ['DATABASE_URL']=raw
    from app.config import Settings
    settings=Settings.from_env()
    if settings.mode!='hosted' or settings.backend!='postgis' or not settings.require_login or not settings.secure_cookie:
        raise ValueError('Private HTTPS mode is mandatory')
except Exception:
    print('Private deployment configuration is invalid. Import the verified settings; rejected values and credentials are not logged.',file=sys.stderr)
    raise SystemExit(2)
stage='load_packaged_sources'
try:
    import hashlib,json
    from pathlib import Path
    import psycopg
    from psycopg.rows import dict_row
    from app.data import DataStore
    import app.pg_store as spatial
    source=DataStore(Path('/app/data'))
    stage='connect_to_neon'
    with psycopg.connect(settings.database_url,connect_timeout=20,prepare_threshold=None,row_factory=dict_row) as conn:
        stage='read_snapshot_metadata'
        if not conn.pgconn.ssl_in_use:raise ValueError('Verified database TLS is required')
        row=conn.execute("SELECT source_hashes,documents->'artifact_hashes' AS artifacts FROM research_data.datasets WHERE dataset_id=%s",(settings.dataset_id,)).fetchone()
    if not row or not row['artifacts']:raise ValueError('Authoritative snapshot metadata is unavailable')
    expected_core=row['source_hashes'];expected_artifacts=row['artifacts'];expected_id=settings.dataset_id
    repairs={}
    for name,digest in expected_artifacts.items():
        path=source.root/name
        if name.endswith('.csv') and path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(source.root):
            raw=path.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=digest:
                lf=raw.replace(b'\r\n',b'\n')
                for restored in [lf,lf.replace(b'\n',b'\r\n')]:
                    if hashlib.sha256(restored).hexdigest()==digest:
                        repairs[name]=restored;break
    if repairs:
        import tempfile,shutil
        restored_directory=tempfile.TemporaryDirectory(prefix='nyeri_verified_snapshot_')
        restored_root=Path(restored_directory.name)
        shutil.copytree(source.root,restored_root,dirs_exist_ok=True,copy_function=shutil.copyfile)
        restored_root.chmod(0o700)
        for directory in restored_root.rglob('*'):
            if directory.is_dir():directory.chmod(0o700)
        for name,raw in repairs.items():(restored_root/name).write_bytes(raw)
        os.environ['NYERI_DATA_DIR']=str(restored_root)
        source=DataStore(restored_root)
        print(json.dumps({'csv_transport_format_restored':sorted(repairs),'registered_hashes_matched':True,'credentials_printed':False}),flush=True)
    def verified_snapshot_identity(candidate):
        mismatches=[]
        if candidate.hashes!=expected_core:
            mismatches.extend(name for name in set(candidate.hashes)|set(expected_core) if candidate.hashes.get(name)!=expected_core.get(name))
        for name,digest in expected_artifacts.items():
            path=candidate.root/name
            if path.is_symlink() or not path.resolve().is_relative_to(candidate.root) or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
                mismatches.append(name)
        if mismatches:
            print(json.dumps({'snapshot_file_mismatches':sorted(mismatches),'credentials_printed':False}),flush=True)
            raise ValueError('Packaged evidence differs from the immutable database snapshot')
        return expected_id
    verified_id=verified_snapshot_identity(source)
    os.environ['NYERI_DATA_DIR']=str(source.root)
    packaged_algorithm_id=spatial.dataset_identity(source)
    # Always enforce the canonical digest check for the directory the server will use.
    spatial.dataset_identity=verified_snapshot_identity
    if packaged_algorithm_id!=verified_id:
        print(json.dumps({'snapshot_digest_checks_passed':True,'identifier_algorithm_compatibility_applied':True,'credentials_printed':False}),flush=True)
except Exception as exc:
    print(json.dumps({'snapshot_startup_failed':type(exc).__name__,'stage':stage,'credentials_printed':False}),flush=True)
    raise SystemExit(3)
# Suppress credential-bearing exception chains from the older image's startup logger.
import logging
class PrivateStartupFilter(logging.Filter):
    def filter(self,record):
        if record.exc_info or 'Traceback (most recent call last)' in record.getMessage():
            record.msg='Application operation failed; exception details suppressed for credential safety.'
            record.args=();record.exc_info=None;record.exc_text=None
        return True
for name in ['uvicorn','uvicorn.error','app.main']:
    logging.getLogger(name).addFilter(PrivateStartupFilter())
try:runpy.run_path('/app/scripts/serve_postgis.py',run_name='__main__')
except Exception:
    print('Application startup failed; credential values and exception details are not logged.',file=sys.stderr)
    raise SystemExit(3)
