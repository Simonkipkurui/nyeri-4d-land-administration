# Run the actual PostGIS application locally

The local database-backed mode uses the same spatial/authentication code as the hosted mode. It keeps sign-in mandatory but uses loopback HTTP and therefore does not set Secure cookies locally. The original file/SQLite launcher is a legacy alternative, not the PostGIS application.

## Existing local PostgreSQL/PostGIS server

Create a dedicated database using your database administration tools. Install Python 3.12, create a private environment and install `requirements-hosted.txt`. Set `DATABASE_ADMIN_URL` privately to an owner connection URI for that database. Run the same migration, database-role creation, source import and application-account commands documented in `HOSTING.md`. The extension must be installed on your PostgreSQL server; `CREATE EXTENSION` enables it but cannot install missing operating-system binaries.

After provisioning, remove the owner URI from the environment. Set `DATABASE_URL` privately to the connection URI for `research_app`, and set the following nonsecret configuration:

```powershell
$env:APP_MODE = 'local'
$env:DATA_BACKEND = 'postgis'
$env:REQUIRE_LOGIN = 'true'
$env:NYERI_SECURE_COOKIE = 'false'
.\.venv\Scripts\python.exe -I scripts\serve_postgis.py
```

Open `http://127.0.0.1:8000/` in a browser and sign in. Keep the console open. All private data are read through the API; the page is not a static data file. Set `PORT=8001` if port 8000 is already occupied. The normal local entry point binds loopback only. `Start PostGIS app.cmd` is a convenience wrapper after the environment and database have been configured.

## Docker alternative

`compose.yaml` supplies an isolated PostGIS server, operator container and web application. Install Docker Desktop with Linux containers. Select a currently supported PostGIS image tag/digest via `POSTGIS_IMAGE`; do not use an unreviewed `latest` tag. A PostgreSQL 16+/PostGIS 3.x image is appropriate to inspect, but the exact Docker image must be verified before use. Set private `POSTGRES_PASSWORD`, `DATABASE_ADMIN_URL` and `DATABASE_URL` in your terminal. Within Compose, the database hostname is `db`, its internal port is 5432, the database is `research`, the owner is `research_owner`, and the web login is `research_app`. The external database port is loopback 5433. URIs must correctly encode passwords.

Validate configuration and start the database, then run the trusted operator commands. These commands contain no password values:

```powershell
docker compose config --quiet
docker compose up -d db
docker compose run --rm operator migrate
docker compose run --rm operator create-app-role
docker compose run --rm operator import
docker compose run --rm operator create-user --username researcher --role reviewer
docker compose run --rm operator check
docker compose up --build app
```

The app publishes only on `127.0.0.1:8000`. The operator prompts for hidden database/app passwords; no account is created automatically. The owner URL belongs only to the operator service, and the application receives only the restricted database login. The named database volume contains private accounts/reviews. Do not use `docker compose down -v` unless you deliberately intend to destroy that database after an appropriate backup.

The PostgreSQL implementation was executed here against a real local PostgreSQL 14/PostGIS 3.2 server. Docker Desktop, the chosen Docker image, Windows launch and cloud provider connectivity were not executed in this session. These are distinct tests; passing database tests is not a claim that every deployment environment has been verified.
