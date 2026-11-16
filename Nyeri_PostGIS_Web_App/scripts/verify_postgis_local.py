"""Local verification only: own a disposable foreground PostgreSQL process for the tests."""
from pathlib import Path
import os,sys,subprocess,time,socket,json,secrets,hashlib
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import psycopg
from psycopg.rows import dict_row
from psycopg import sql
from app.data import DataStore
from app.pg_store import dataset_identity
from scripts.postgres_admin import import_snapshot
pg=Path('/tmp/pg-root');cluster=Path('/tmp/nyeri-pg-cluster')
out=ROOT/'docs'/'fullstack_tests';out.mkdir(parents=True,exist_ok=True)
with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
env=os.environ.copy();env['LD_LIBRARY_PATH']=str(pg/'usr/lib/x86_64-linux-gnu');env['PROJ_LIB']=str(pg/'usr/share/proj')
original={str(p.relative_to(ROOT/'data')):hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'data').rglob('*') if p.is_file()}
log=(out/'postgres.log').open('w')
process=subprocess.Popen([str(pg/'usr/lib/postgresql/14/bin/postgres'),'-D',str(cluster),'-h','127.0.0.1','-p',str(port),'-k','/tmp','-c','dynamic_library_path='+str(pg/'usr/lib/postgresql/14/lib'),'-c','shared_buffers=32MB'],env=env,stdout=log,stderr=subprocess.STDOUT,cwd='/tmp')
try:
    admin=f'postgresql://{os.environ["USER"]}@127.0.0.1:{port}/postgres'
    for _ in range(80):
        try:
            with psycopg.connect(admin,connect_timeout=1):break
        except psycopg.Error:
            if process.poll() is not None:raise RuntimeError('PostgreSQL start failed; inspect postgres.log')
            time.sleep(.2)
    db='nyeri_test_'+secrets.token_hex(4)
    with psycopg.connect(admin,autocommit=True) as conn:conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(db)))
    dsn=admin.rsplit('/',1)[0]+'/'+db
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        for name in ['postgis_schema.sql','pg_spatial.sql','pg_auth.sql']:conn.execute((ROOT/'deploy'/name).read_text())
        password=secrets.token_urlsafe(30)
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname='research_app'").fetchone():
            conn.execute(sql.SQL('CREATE ROLE research_app LOGIN PASSWORD {}').format(sql.Literal(password)))
        else:conn.execute(sql.SQL('ALTER ROLE research_app PASSWORD {}').format(sql.Literal(password)))
        for name in ['pg_spatial.sql','pg_auth.sql']:conn.execute((ROOT/'deploy'/name).read_text())
        identity,created=import_snapshot(conn,ROOT/'data')
        assert created
        assert import_snapshot(conn,ROOT/'data')==(identity,False)
        version=conn.execute('SELECT PostGIS_Full_Version() AS version').fetchone()['version']
        size=conn.execute('SELECT pg_database_size(current_database()) AS size').fetchone()['size']
    appdsn=f'postgresql://research_app:{password}@127.0.0.1:{port}/{db}'
    test_env=os.environ.copy();test_env.update(PG_RUNTIME_TEST_DSN=dsn,PG_RUNTIME_TEST_DATASET=identity,PG_FULLSTACK_TEST_DSN=dsn,PG_APP_TEST_DSN=appdsn)
    test=subprocess.run([sys.executable,'-I','-m','pytest','tests/test_pg_runtime.py','tests/test_postgis_app.py','tests/test_continuation.py','-q','--junitxml='+str(out/'postgis_junit.xml')],cwd=ROOT,env=test_env,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=120)
    (out/'postgis_tests.log').write_text(test.stdout)
    browser_code=None
    if test.returncode==0 and os.getenv('BROWSER_OPTIONS_FILE'):
        browser=subprocess.run([sys.executable,'-I','tests/browser_postgis.py'],cwd=ROOT,env=test_env,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=100)
        (out/'browser_run.log').write_text(browser.stdout);print(browser.stdout);browser_code=browser.returncode
    unchanged=all(hashlib.sha256((ROOT/'data'/name).read_bytes()).hexdigest()==expected for name,expected in original.items())
    report={'state':'passed' if test.returncode==0 and unchanged and browser_code in {None,0} else 'failed','browser_returncode':browser_code,'database_engine':version,'database_bytes':size,'dataset_id':identity,'source_files_unchanged':unchanged,'real_postgis':True,'cloud_deployed':False,'test_returncode':test.returncode}
    (out/'verification.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2));print(test.stdout)
    raise SystemExit(test.returncode or (browser_code or 0))
finally:
    process.terminate()
    try:process.wait(timeout=10)
    except subprocess.TimeoutExpired:process.kill();process.wait()
    log.close()
