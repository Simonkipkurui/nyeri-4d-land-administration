"""Trusted CLI entry point; supports `python -I /absolute/path/app/manage.py ...`."""
from pathlib import Path
import sys

if __package__ in {None, ""}:
    # Add only this trusted application's code directory, never the input data path.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse
import getpass
import json
import warnings

from app.config import Settings
from app.data import DataStore
from app.runtime import RuntimeDB


def main(argv=None):
    parser = argparse.ArgumentParser(description="Local non-authoritative research API administration")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db", help="Validate sources and initialize an isolated runtime (no users)")
    sub.add_parser("check", help="Read source snapshot and verify runtime identity, SQLite integrity and audit chain")
    user = sub.add_parser("create-user", help="Create an account using a hidden interactive password prompt")
    user.add_argument("username")
    user.add_argument("--role", choices=["viewer", "reviewer", "admin"], required=True)
    serve = sub.add_parser("serve", help="Serve only on 127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
        if args.command == "serve":
            if not 1024 <= args.port <= 65535:
                raise ValueError("Port must be between 1024 and 65535")
            import uvicorn
            from app.main import create_app
            uvicorn.run(create_app(settings), host="127.0.0.1", port=args.port, proxy_headers=False)
            return 0
        data = DataStore(settings.data_dir)
        db = RuntimeDB(settings.runtime_for(data.identity), data.identity)
        if args.command == "check":
            result = db.check()
            eo = data.eo()
            print(json.dumps({"case_study": data.manifest["case_study"], "counts": data.manifest["counts"],
                              "source_sha256": data.hashes, "runtime": str(db.path), "checks": result,
                              "eo_state": eo["status"]["state"]}, indent=2))
        else:
            db.initialize()
            if args.command == "create-user":
                with warnings.catch_warnings():
                    warnings.simplefilter("error", getpass.GetPassWarning)
                    password = getpass.getpass("Password (12–256 characters; hidden): ")
                    confirm = getpass.getpass("Confirm password (hidden): ")
                if password != confirm:
                    raise ValueError("Passwords did not match")
                db.create_user(args.username, password, args.role)
                del password, confirm
                print(f"Created {args.role} account {args.username!r}; no password is written to output.")
            else:
                print(json.dumps({"initialized": True, "case_study": data.manifest["case_study"],
                                  "runtime": str(db.path), "users_created": 0}, indent=2))
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        # CLI errors may describe local paths, never password values or DB DSNs.
        print(f"Command failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
