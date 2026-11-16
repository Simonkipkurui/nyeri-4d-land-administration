"""Serve the actual PostgreSQL/PostGIS application; never migrate or provision on startup."""
from pathlib import Path
import os,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import Settings
import uvicorn

if __name__=='__main__':
    settings=Settings.from_env()
    if settings.backend!='postgis':raise SystemExit('DATA_BACKEND=postgis is required. Configure the database before starting.')
    from app.main import create_app
    port=int(os.getenv('PORT','8000'))
    if not 1024<=port<=65535:raise SystemExit('PORT must be 1024–65535')
    host='0.0.0.0' if settings.mode=='hosted' or os.getenv('CONTAINER_MODE')=='true' else '127.0.0.1'
    uvicorn.run(create_app(settings),host=host,port=port,proxy_headers=False,access_log=False,
                limit_concurrency=24,timeout_keep_alive=5)
