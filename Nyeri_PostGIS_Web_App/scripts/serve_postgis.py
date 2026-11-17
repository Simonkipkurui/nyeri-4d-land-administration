"""Serve the private PostGIS application. Never migrate or provision during startup."""
from pathlib import Path
import os,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import Settings
import uvicorn


def main():
    try:
        settings=Settings.from_env()
    except Exception as exc:
        # Configuration/library exception text can contain credentials: never print it or a traceback.
        print(f'Configuration validation failed ({type(exc).__name__}). Import the complete verified Render environment settings. Credential values are not logged.',file=sys.stderr)
        return 2
    if settings.backend!='postgis':
        print('DATA_BACKEND must be postgis. Configure the database before starting.',file=sys.stderr)
        return 2
    try:port=int(os.getenv('PORT','8000'))
    except ValueError:
        print('PORT must be a whole number; rejected values are not logged.',file=sys.stderr)
        return 2
    if not 1024<=port<=65535:
        print('PORT must be 1024–65535.',file=sys.stderr)
        return 2
    host='0.0.0.0' if settings.mode=='hosted' or os.getenv('CONTAINER_MODE')=='true' else '127.0.0.1'
    try:
        from app.main import create_app
        uvicorn.run(create_app(settings),host=host,port=port,proxy_headers=False,access_log=False,
                    limit_concurrency=24,timeout_keep_alive=5)
    except Exception as exc:
        print(f'Application startup failed ({type(exc).__name__}). Check the private deployment configuration; credential values are not logged.',file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
