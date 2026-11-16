"""Configuration without embedded credentials or a network-service dependency."""
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from pathlib import Path
import os

ROOT = Path(__file__).resolve().parents[1]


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
        if self.backend=='postgis' and not self.database_url:
            raise ValueError('DATABASE_URL is required for PostGIS mode')
        if self.mode=='hosted':
            parsed=urlsplit(self.public_url)
            if parsed.scheme!='https' or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password or '*' in parsed.netloc:
                raise ValueError('APP_PUBLIC_URL must be an exact HTTPS origin, without a path or credentials')
            if self.backend!='postgis' or not self.require_login or not self.secure_cookie:
                raise ValueError('Hosted mode requires PostGIS, private sign-in and Secure cookies')
            from psycopg.conninfo import conninfo_to_dict
            params=conninfo_to_dict(self.database_url)
            if params.get('sslmode')!='verify-full':
                raise ValueError('Hosted DATABASE_URL must use sslmode=verify-full and a trusted root certificate')
        return self

    @classmethod
    def from_env(cls):
        secure = os.getenv("NYERI_SECURE_COOKIE", "false").lower()
        if secure not in {"true", "false", "1", "0"}:
            raise ValueError("NYERI_SECURE_COOKIE must be true or false")
        seconds = int(os.getenv("NYERI_SESSION_SECONDS", "28800"))
        if not 60 <= seconds <= 86400:
            raise ValueError("NYERI_SESSION_SECONDS must be between 60 and 86400")
        runtime = os.getenv("NYERI_RUNTIME_DIR")
        mode=os.getenv('APP_MODE','local')
        private=os.getenv('REQUIRE_LOGIN','true' if mode=='hosted' else 'false').lower()
        if private not in {'true','false','1','0'}: raise ValueError('REQUIRE_LOGIN must be boolean')
        return cls(
            data_dir=Path(os.getenv("NYERI_DATA_DIR", str(ROOT / "data"))).resolve(),
            runtime_dir=Path(runtime).resolve() if runtime else None,
            session_seconds=seconds,
            secure_cookie=secure in {"true", "1"},
            backend=os.getenv('DATA_BACKEND','files'),mode=mode,require_login=private in {'true','1'},
            public_url=os.getenv('APP_PUBLIC_URL','').rstrip('/'),database_url=os.getenv('DATABASE_URL',''),
            dataset_id=os.getenv('DATASET_ID',''),
        ).validate()

    def runtime_for(self, identity: str) -> Path:
        runtime = (self.runtime_dir or ROOT / "runtime" / identity[:20]).resolve()
        data = self.data_dir.resolve()
        if runtime == data or data in runtime.parents or runtime in data.parents:
            raise ValueError("Runtime and source-data directories must be disjoint")
        return runtime
