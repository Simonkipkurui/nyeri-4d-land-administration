# 4D Land Administration platform (gazetteer, bitemporal cadastre, OGC services, USSD/SMS channels)
# Stage 1 builds the web client from web/src, so the image always serves the client that matches the source.
FROM node:20-bookworm-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/src ./src
RUN mkdir -p dist && npx esbuild src/main.js --bundle --minify --outfile=dist/main.js \
 && cp src/*.html src/*.css src/*.png src/sw.js src/signin.js src/manifest.webmanifest dist/ && cp node_modules/ol/ol.css dist/ \
 && mkdir -p dist/cesium && cp -r node_modules/cesium/Build/Cesium/. dist/cesium/   # CesiumJS for the 3D view, loaded only when it is opened

FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/opt/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends \
      mapserver-bin postgresql-client python3 python3-venv \
      fonts-dejavu-core proj-data ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN python3 -m venv /opt/venv && pip install --no-cache-dir -r requirements.txt
COPY . .
COPY --from=web /web/dist ./web/dist
# the configuration files were written for the development machine; point them at /app
RUN grep -rl '/home/claude/o3/platform' ogc wps | xargs -r sed -i 's|/home/claude/o3/platform|/app|g' \
 && mkdir -p wps/out && chmod +x deploy/start.sh \
 && useradd --system --home /app o3 && chown -R o3 /app/ogc /app/wps
USER o3
# trusted roots for verified TLS to the database (sslmode=verify-full in managed PostgreSQL URLs)
ENV O3_HOSTED=1 WEB_CONCURRENCY=2 PGSSLROOTCERT=/etc/ssl/certs/ca-certificates.crt
EXPOSE 8000
CMD ["/app/deploy/start.sh"]
