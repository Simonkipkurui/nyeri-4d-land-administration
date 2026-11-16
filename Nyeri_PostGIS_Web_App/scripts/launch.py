"""Portable local launcher. Creates an isolated environment; never changes GIS sources."""
from pathlib import Path
import argparse,os,subprocess,sys,time,socket,venv,webbrowser
ROOT=Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser(description='Run the local cadastral research system (not a legal registry)')
    p.add_argument('--data-dir',default=str(ROOT/'data'));p.add_argument('--port',type=int,default=8000)
    p.add_argument('--no-browser',action='store_true');p.add_argument('--skip-install',action='store_true',help='Use an already provisioned environment')
    p.add_argument('--install-eo',action='store_true',help='Install optional EO/ML and ingestion dependencies')
    p.add_argument('--recompute-eo',action='store_true',help='Run the checkpoint-aware Planetary Computer workflow before serving')
    p.add_argument('--check',action='store_true',help='Validate sources and runtime, then exit')
    p.add_argument('--create-user',metavar='USERNAME');p.add_argument('--role',choices=['viewer','reviewer','admin'],default='reviewer')
    args=p.parse_args()
    if not (3,10)<=sys.version_info[:2]<=(3,12):
        print('Use Python3.10,3.11 or3.12. Python3.10 was used for the recorded tests.',file=sys.stderr);return 2
    if not 1024<=args.port<=65535:p.error('Port must be1024–65535')
    chosen=os.environ.get('RESEARCH_PYTHON')
    if chosen:python=Path(chosen).absolute()  # Preserve a venv executable symlink; resolving it loses the venv.
    else:
        envdir=ROOT/'.venv'
        if not envdir.exists():print('Creating private Python environment…',flush=True);venv.EnvBuilder(with_pip=True).create(envdir)
        python=envdir/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if not python.is_file():raise RuntimeError('Python environment executable was not found')
    def run(items):subprocess.run([str(python),*items],cwd=ROOT,env=env,check=True)
    env=os.environ.copy();env['NYERI_DATA_DIR']=str(Path(args.data_dir).resolve())
    probe=subprocess.run([str(python),'-I','-c','import fastapi,uvicorn,shapely,pydantic'],capture_output=True)
    if not args.skip_install and probe.returncode:
        run(['-m','pip','install','--disable-pip-version-check','-r',str(ROOT/'requirements-core.txt')])
    if not args.skip_install and (args.install_eo or args.recompute_eo):
        run(['-m','pip','install','--disable-pip-version-check','-r',str(ROOT/'requirements-processing.txt')])
    if args.skip_install and probe.returncode:raise RuntimeError('Required runtime libraries are missing. Run without --skip-install, or open Open offline app.html.')
    if args.recompute_eo:run(['-I',str(ROOT/'pipeline/eo_pipeline.py'),'--data-dir',env['NYERI_DATA_DIR'],'--stage','all'])
    manage=str(ROOT/'app/manage.py');run(['-I',manage,'init-db'])
    if args.create_user:
        run(['-I',manage,'create-user',args.create_user,'--role',args.role]);return 0
    if args.check:run(['-I',manage,'check']);return 0
    address=f'http://127.0.0.1:{args.port}/'
    with socket.socket() as check_socket:
        try:check_socket.bind(('127.0.0.1',args.port))
        except OSError:raise RuntimeError(f'Port {args.port} is in use. Try --port {args.port+1}; no existing process was stopped.')
    print(f'Starting {address}\nRead-only maps require no login. Create a local reviewer account for saved review actions.\nKeep this window open; press Ctrl+C to stop.',flush=True)
    process=subprocess.Popen([str(python),'-I',manage,'serve','--port',str(args.port)],cwd=ROOT,env=env)
    try:
        for _ in range(240):
            if process.poll() is not None:raise RuntimeError('The server stopped before it was ready. Read the error above, or use Open offline app.html.')
            try:
                with socket.create_connection(('127.0.0.1',args.port),timeout=.25):break
            except OSError:time.sleep(.25)
        else:raise RuntimeError('Server startup exceeded 60 seconds. Run --check to diagnose the data snapshot.')
        print(f'Ready: {address}',flush=True)
        if not args.no_browser:webbrowser.open(address)
        return process.wait()
    except KeyboardInterrupt:return 0
    finally:
        if process.poll() is None:
            process.terminate()
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:process.kill();process.wait()

if __name__=='__main__':
    try:raise SystemExit(main())
    except subprocess.CalledProcessError as e:print(f'Command failed (exit {e.returncode}). Check network/dependencies or use a different local port. Original GIS files were not modified.',file=sys.stderr);raise SystemExit(e.returncode)
    except Exception as e:print(f'Unable to start: {e}',file=sys.stderr);raise SystemExit(1)
