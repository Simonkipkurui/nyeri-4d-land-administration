"""Run the private portal behind a trusted HTTPS reverse proxy; no .env loading."""
import os
from pathlib import Path
import sys

# Explicit project import path also works when this script is invoked with python -I.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if __name__ == "__main__":
    import uvicorn
    try:
        port = int(os.environ.get("PORT", "8000"))
        if not 1 <= port <= 65535:
            raise ValueError()
    except ValueError:
        raise SystemExit("PORT must be a valid TCP port; rejected value suppressed") from None
    uvicorn.run("app.portal:create_app", factory=True, host="0.0.0.0", port=port,
                workers=1, proxy_headers=False,
                access_log=False, log_level="warning")
