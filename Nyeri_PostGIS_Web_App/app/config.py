"""Configuration without embedded credentials or a network-service dependency."""
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from pathlib import Path
import os

ROOT = Path(__file__).resolve().parents[1]


def env_text(name, default=''):
    value=os.getenv(name,default).strip()
    # Tolerate copying a complete KEY=value line or surrounding quotes, never guess a truncated URI.
    if value.startswith(name+'='):value=value[len(name)+1:].strip()
    if len(value)>=2 and value[0]==value[-1] and value[0] in {'\"',"'"}:value=value[1:-1].strip()
    if any(ord(c)<32 for c in value):raise ValueError(f'{name} must contain a single value, without control characters')
    return value


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    runtime_dir: Path | None = None
    web_dir: Path = ROOT / "web"
    session_seconds: int = 8 * 60 * 60
    secure_cookie: bool = False
    backend: str = 'files'
    mode: str = 'local'
    require_login: bool = False
    public_url: str = ''
    database_url: str = field(default='', repr=False)
    dataset_id: str = ''

    def validate(self):
        if self.backend not in {'files','postgis'} or self.mode not in {'local','hosted'}:
            raise ValueError('Unknown application mode or storage backend')
        params={}
        if self.backend=='postgis':
            if not self.require_login:raise ValueError('This private PostGIS application requires REQUIRE_LOGIN=true')
            if not self.database_url:raise ValueError('DATABASE_URL is required for PostGIS mode')
            if self.mode=='hosted' and not self.database_url.startswith(('postgresql://','postgres://')):
                raise ValueError('DATABASE_URL must be a complete PostgreSQL URI, not a partial credential or connection fragment')
            from psycopg.conninfo import conninfo_to_dict
            try:params=conninfo_to_dict(self.database_url)
            except Exception:
                # libpq errors can contain pieces of a password. Suppress the original error and its chain.
                raise ValueError('DATABASE_URL is invalid. Import the verified private deployment settings; credential details are suppressed') from None
        if (os.getenv('RENDER','').lower()=='true' or os.getenv('RENDER_SERVICE_ID')) and self.mode!='hosted':
            raise ValueError('Render deployments require APP_MODE=hosted; local mode is not allowed on the hosted service')
        if self.mode=='hosted':
            parsed=urlsplit(self.public_url)
            if parsed.scheme!='https' or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password or '*' in parsed.netloc:
                raise ValueError('APP_PUBLIC_URL must be an exact HTTPS origin, without a path or credentials')
            if self.backend!='postgis' or not self.require_login or not self.secure_cookie:
                raise ValueError('Hosted mode requires PostGIS, private sign-in and Secure cookies')
            if params.get('sslmode')!='verify-full':
                raise ValueError('Hosted DATABASE_URL must use sslmode=verify-full and a trusted root certificate')
        return self

    @classmethod
    def from_env(cls):
        secure = env_text('NYERI_SECURE_COOKIE','false').lower()
        if secure not in {"true", "false", "1", "0"}:
            raise ValueError("NYERI_SECURE_COOKIE must be true or false")
        try:seconds=int(env_text('NYERI_SESSION_SECONDS','28800'))
        except ValueError:raise ValueError('NYERI_SESSION_SECONDS must be a whole number; rejected values are suppressed') from None
        if not 60 <= seconds <= 86400:
            raise ValueError("NYERI_SESSION_SECONDS must be between 60 and 86400")
        runtime = env_text('NYERI_RUNTIME_DIR')
        mode=env_text('APP_MODE','local')
        private=env_text('REQUIRE_LOGIN','true' if mode=='hosted' else 'false').lower()
        if private not in {'true','false','1','0'}: raise ValueError('REQUIRE_LOGIN must be boolean')
        return cls(
            data_dir=Path(os.getenv("NYERI_DATA_DIR", str(ROOT / "data"))).resolve(),
            runtime_dir=Path(runtime).resolve() if runtime else None,
            session_seconds=seconds,
            secure_cookie=secure in {"true", "1"},
            backend=env_text('DATA_BACKEND','files'),mode=mode,require_login=private in {'true','1'},
            public_url=env_text('APP_PUBLIC_URL').rstrip('/'),database_url=env_text('DATABASE_URL'),
            dataset_id=env_text('DATASET_ID'),
        ).validate()

    def runtime_for(self, identity: str) -> Path:
        runtime = (self.runtime_dir or ROOT / "runtime" / identity[:20]).resolve()
        data = self.data_dir.resolve()
        if runtime == data or data in runtime.parents or runtime in data.parents:
            raise ValueError("Runtime and source-data directories must be disjoint")
        return runtime
