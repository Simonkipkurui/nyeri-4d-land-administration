#!/bin/sh
# Container entry point for the hosted service (Render or any container host)
set -e
cd /app
python3 deploy/bootstrap.py
. /tmp/o3.env
# MapServer and PyWPS read their connection and public address from their own configuration files
sed -i "s|host=localhost dbname=cadastre user=web_app password=web_app_pw|${O3_MS_DSN}|g" ogc/cadastre.map
PUBLIC="${RENDER_EXTERNAL_URL:-${APP_PUBLIC_URL:-http://localhost:${PORT:-8000}}}"
sed -i "s|http://localhost:8000|${PUBLIC}|g" wps/pywps.cfg
unset DATABASE_URL KISII_DATABASE_URL O3_DATABASE_URL O3_OWNER_DATABASE_URL O3_ADMIN_PASSWORD O3_MS_DSN
exec uvicorn app:app --app-dir api --host 0.0.0.0 --port "${PORT:-8000}" --workers "${WEB_CONCURRENCY:-2}" --proxy-headers --forwarded-allow-ips='*'
