"""First-start set-up of the hosted database. Safe to run on every start: it only acts on what is missing.
Uses O3_DATABASE_URL if set, otherwise DATABASE_URL (the existing service setting). With DATABASE_URL it creates and uses a
separate database (O3_DATABASE, default fourd_o3) so that any data already in the original database are not touched.
Writes /tmp/o3.env with the connection settings for the application, MapServer and PyWPS. Never prints passwords."""
import os, sys, re, hmac, hashlib, secrets, subprocess, socket, ipaddress, urllib.parse as up, time
import psycopg
from psycopg import sql

HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE)
DUMP = os.path.join(APP, 'db', 'o3_release.dump'); GRANTS = os.path.join(APP, 'db', 'grants.sql')
WEB_ROLE = os.environ.get('O3_WEB_ROLE', 'o3_web_app')
log = lambda *a: print('[bootstrap]', *a, flush=True)
# verified TLS (sslmode=verify-full) needs trusted roots; use the system bundle unless one is configured
for _ca in ('/etc/ssl/certs/ca-certificates.crt', '/etc/pki/tls/certs/ca-bundle.crt'):
    if os.path.exists(_ca): os.environ.setdefault('PGSSLROOTCERT', _ca); break

# O3_DATABASE_URL: use that database as it is. O3_OWNER_DATABASE_URL (or DATABASE_URL): an owner login used only to
# create and fill a separate database (O3_DATABASE, default fourd_o3); the database in that URL is never changed.
src = os.environ.get('O3_DATABASE_URL') or os.environ.get('O3_OWNER_DATABASE_URL') or os.environ.get('DATABASE_URL')
if not src: sys.exit('[bootstrap] set O3_DATABASE_URL (or DATABASE_URL) to a PostgreSQL/PostGIS connection URL')
u = up.urlsplit(src)
q = dict(up.parse_qsl(u.query))
# Some hosts (Render among them) have no IPv6 route, while the database name resolves to IPv6 first.
# Pin an IPv4 address with hostaddr; the host name is still used for TLS (SNI) and certificate checks.
def _is_ip(h):
    try: ipaddress.ip_address(h); return True
    except ValueError: return False
if u.hostname and 'hostaddr' not in q and not _is_ip(u.hostname) and os.environ.get('O3_IPV4', '1') == '1':
    try:
        q['hostaddr'] = socket.getaddrinfo(u.hostname, u.port or 5432, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
        log('using IPv4 address for', u.hostname)
    except OSError as e:
        log('no IPv4 address found for', u.hostname, '-', e)
u = u._replace(query=up.urlencode(q))
src_conn = up.urlunsplit(u)
owner_dbname = u.path.lstrip('/') or 'postgres'

def with_db(url_parts, db, user=None, pw=None):
    netloc = url_parts.netloc
    if user is not None:
        host = netloc.rsplit('@', 1)[-1]
        netloc = f'{up.quote(user)}:{up.quote(pw)}@{host}'
    return up.urlunsplit((url_parts.scheme, netloc, '/' + db, url_parts.query, ''))

def connect(url, **kw):
    for i in range(12):           # serverless databases may need a few seconds to wake up
        try: return psycopg.connect(url, connect_timeout=15, **kw)
        except psycopg.OperationalError as e:
            if i == 11: raise
            log('database not reachable yet, retrying:', str(e).split('\n')[0][:120]); time.sleep(5)

target_db = owner_dbname
if not os.environ.get('O3_DATABASE_URL'):
    target_db = os.environ.get('O3_DATABASE', 'fourd_o3')
    with connect(src_conn, autocommit=True) as c:
        if not c.execute('SELECT 1 FROM pg_database WHERE datname=%s', [target_db]).fetchone():
            try:
                c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(target_db))); log('created database', target_db)
            except psycopg.Error as e:
                sys.exit(f'[bootstrap] cannot create database {target_db} with DATABASE_URL ({e.diag.message_primary}). '
                         'Set O3_OWNER_DATABASE_URL to the Neon owner connection URL (role neondb_owner), or create an empty PostGIS database and set O3_DATABASE_URL to it.')
owner_url = with_db(u, target_db)

secret = hmac.new(src.encode(), b'o3-web-role', hashlib.sha256).hexdigest()   # stable across restarts, never stored
with connect(owner_url, autocommit=True) as c:
    for ext in ('postgis', 'pg_trgm', 'unaccent', 'btree_gist', 'fuzzystrmatch', 'pgcrypto'):
        c.execute(sql.SQL('CREATE EXTENSION IF NOT EXISTS {}').format(sql.Identifier(ext)))
    if not c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', [WEB_ROLE]).fetchone():
        c.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD {}').format(sql.Identifier(WEB_ROLE), sql.Literal(secret))); log('created application role', WEB_ROLE)
    else:
        c.execute(sql.SQL('ALTER ROLE {} LOGIN PASSWORD {}').format(sql.Identifier(WEB_ROLE), sql.Literal(secret)))
    loaded = c.execute("SELECT to_regclass('gaz.feature') IS NOT NULL").fetchone()[0]
if not loaded:
    log('loading the gazetteer and 4D cadastre into', target_db)
    pg_url = owner_url
    # extensions were created above by the owner; their entries (and comments on them) are skipped from the archive
    toc = subprocess.run(['pg_restore', '-l', DUMP], capture_output=True, text=True, check=True).stdout.splitlines()
    keep = [l for l in toc if not re.search(r' (EXTENSION|COMMENT) - (EXTENSION )?\w+ *$', l) and ' SCHEMA - public ' not in l and 'spatial_ref_sys' not in l]
    lst = '/tmp/o3_restore.list'; open(lst, 'w').write('\n'.join(keep) + '\n')
    r = subprocess.run(['pg_restore', '--no-owner', '--no-acl', '--single-transaction', '-L', lst, '-d', pg_url, DUMP], capture_output=True, text=True)
    errs = [l for l in r.stderr.splitlines() if 'error' in l.lower()]
    if r.returncode != 0:
        log('pg_restore reported', len(errs), 'errors'); [log(' ', e[:200]) for e in errs[:15]]
        sys.exit('[bootstrap] restore failed')
    log('restore finished')
with connect(owner_url, autocommit=True) as c:
    g = open(GRANTS).read().replace('web_app', WEB_ROLE)
    c.execute(g)
    # schema changes made after the release dump, applied in order (each file is idempotent)
    mig = os.path.join(APP, 'db', 'migrations')
    for f in sorted(os.listdir(mig)) if os.path.isdir(mig) else []:
        if f.endswith('.sql'):
            c.execute(open(os.path.join(mig, f)).read().replace('web_app', WEB_ROLE)); log('applied', f)
    # the hosted service starts without the demonstration accounts; the first administrator is created here
    if not c.execute("SELECT 1 FROM app.account WHERE role='admin' AND active").fetchone():
        user = os.environ.get('O3_ADMIN_USER', 'admin'); pw = os.environ.get('O3_ADMIN_PASSWORD')
        shown = not pw
        if not pw: pw = secrets.token_urlsafe(12) + '7a'
        import bcrypt
        h = bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=10)).decode()
        c.execute("INSERT INTO app.account(username, display_name, email, role, password_hash) VALUES (%s,'Platform administrator',%s,'admin',%s) "
                  "ON CONFLICT (username) DO UPDATE SET role='admin', active=true, password_hash=EXCLUDED.password_hash", [user, user + '@admin.invalid', h])
        log(f'administrator account "{user}" created.' + (f' Temporary password: {pw}  (shown once; change it after signing in)' if shown else ' Password taken from O3_ADMIN_PASSWORD.'))

host = u.hostname; port = u.port or 5432
app_url = with_db(u, target_db, WEB_ROLE, secret)
ms = f"host={host} port={port} dbname={target_db} user={WEB_ROLE} password={secret} sslmode={q.get('sslmode', 'prefer')}" + (f" hostaddr={q['hostaddr']}" if q.get('hostaddr') else '')
with open('/tmp/o3.env', 'w') as f:
    f.write(f"export PLATFORM_DSN='{app_url}'\nexport O3_MS_DSN='{ms}'\nexport O3_DB_SECRET='{secret}'\n")
os.chmod('/tmp/o3.env', 0o600)
log('ready: application connects as', WEB_ROLE, 'to', target_db, 'on', host)
