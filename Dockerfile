FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements-hosted.txt /app/
RUN python -m pip install --no-cache-dir -r requirements-hosted.txt && useradd --uid 10001 --create-home research
COPY app /app/app
COPY web /app/web
COPY scripts /app/scripts
COPY deploy /app/deploy
COPY data /app/data
COPY studies /app/studies
COPY studies.json /app/studies.json
# No public static data mount, credentials, offline snapshots or runtime databases.
RUN chmod -R a-w /app && chmod -R a+rX /app
USER 10001
ENV DATA_BACKEND=postgis REQUIRE_LOGIN=true PORT=8000
EXPOSE 8000
CMD ["python", "-I", "/app/scripts/serve_portal.py"]
