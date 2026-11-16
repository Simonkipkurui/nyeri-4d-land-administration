"""Integration tests use real prepared source data and disposable SQLite runtimes only."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # trusted application, also works with python -I -m pytest

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import time

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.data import CORE_FILES, DataError, DataStore
from app.main import COOKIE_NAME, create_app
from app.runtime import RuntimeDB, RuntimeMismatch, TransitionError
from app.security import csrf_for, password_hash, token_hash, verify_password

DATA = ROOT / "data"


def hashes(directory):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in directory.iterdir() if p.is_file()}


@pytest.fixture(scope="module")
def harness(tmp_path_factory):
    before = hashes(DATA)
    settings = Settings(DATA, tmp_path_factory.mktemp("api-runtime"))
    app = create_app(settings)
    password = secrets.token_urlsafe(24)
    with TestClient(app, base_url="http://localhost") as client:
        for role in ("viewer", "reviewer", "admin"):
            app.state.db.create_user(f"test-{role}", password, role)
        yield app, password
    assert hashes(DATA) == before, "API changed packaged source-data bytes"


@pytest.fixture
def client(harness):
    app, _ = harness
    # Lifespan remains open in harness. Each test gets independent cookie storage.
    client = TestClient(app, base_url="http://localhost")
    yield client
    client.close()


def login(client, harness, role="reviewer"):
    response = client.post("/api/login", json={"username": f"test-{role}", "password": harness[1]})
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def new_request(client, harness, role="reviewer"):
    headers = login(client, harness, role)
    uid = harness[0].state.data.features[0]["id"]
    response = client.post("/api/requests", json={"parcel_uid": uid, "request_type": "boundary_discrepancy",
                                                "summary": "Compare source representations; no legal decision."}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json(), headers


def event(client, request_id, headers, action, evidence=None):
    return client.post(f"/api/requests/{request_id}/events", headers=headers,
                       json={"action": action, "notes": "Documented research reason", "evidence_ref": evidence})


def test_read_contract_counts_and_uncertainty(client, harness):
    manifest = client.get("/api/manifest").json()
    assert manifest == harness[0].state.data.manifest
    assert client.get("/api/health").json() == {"status": "ok", "mode": "local", "case_study": manifest["case_study"]}
    map_data = client.get("/api/map").json()
    assert len(map_data["parcels"]["features"]) == manifest["counts"]["active_parcels"]
    assert len(map_data["observations"]["features"]) == manifest["counts"]["observations"]
    assert all(f["properties"]["boundary_type"] == "unconfirmed" and f["properties"]["valid_from"] is None
               for f in map_data["parcels"]["features"])
    assert all(f["properties"]["role"] == "Unclassified" and not f["properties"]["match_confirmed"]
               for f in map_data["observations"]["features"])
    assert len(client.get("/api/gazetteer").json()["entities"]) == manifest["counts"]["gazetteer_entities"]
    assert client.get("/api/methodology").json() == harness[0].state.data.methodology
    for integration in client.get("/api/integrations").json()["items"]:
        assert integration["state"] in {"not_configured", "optional_deployment_supplied", "disabled"}


def test_literal_attribute_and_spatial_search(client, harness):
    store = harness[0].state.data
    first = store.features[0]["properties"]
    result = client.get("/api/parcels", params={"q": first["uid"], "limit": 1}).json()
    assert result["total"] == 1 and result["items"][0]["uid"] == first["uid"]
    assert client.get("/api/parcels", params={"q": "' OR 1=1; DROP TABLE users;--"}).json()["total"] == 0
    result = client.get("/api/parcels", params={"status": first["record_status"], "sheet": first["map_sheet"], "limit": 1000}).json()
    assert all(p["record_status"] == first["record_status"] and p["map_sheet"] == first["map_sheet"] for p in result["items"])
    bounds = store.geometry[0].bounds
    result = client.get("/api/parcels", params={"bbox": ",".join(map(str, bounds)), "limit": 1000}).json()
    assert first["uid"] in {p["uid"] for p in result["items"]}
    assert client.get("/api/parcels", params={"bbox": "0,0,1,1"}).json()["total"] == 0
    assert client.get("/api/parcels", params={"offset": 999999}).json()["items"] == []
    full = client.get("/api/parcels", params={"limit": 2}).json()
    second = client.get("/api/parcels", params={"limit": 1, "offset": 1}).json()
    assert second["items"] == full["items"][1:]
    assert client.get("/api/gazetteer", params={"q": first["parcel_id"]}).json()["entities"]


@pytest.mark.parametrize("params", [
    {"limit": 0}, {"limit": 1001}, {"offset": -1}, {"offset": 1000001}, {"limit": "oops"},
    {"status": "APPROVED"}, {"q": "x" * 201}, {"bbox": "1,2,3"}, {"bbox": "NaN,0,1,1"},
    {"bbox": "0,0,inf,1"}, {"bbox": "181,0,182,1"}, {"bbox": "0,-91,1,1"},
    {"bbox": "1,0,0,1"}, {"bbox": "0,0,0,1"}, {"bbox": "__import__('os'),0,1,1"},
])
def test_query_validation(client, params):
    response = client.get("/api/parcels", params=params)
    assert response.status_code == 422


def test_parcel_detail_and_unknown_references(client, harness):
    store = harness[0].state.data
    uid = store.observations["features"][0]["properties"]["nearest_parcel_uid"]
    detail = client.get(f"/api/parcels/{uid}").json()
    assert set(detail) == {"feature", "observations", "eo_signal", "history"}
    assert detail["feature"]["id"] == uid
    assert detail["observations"] and detail["history"]
    assert all(e["not_legal_event"] for e in detail["history"])
    assert client.get("/api/parcels/unknown-uid").status_code == 404
    assert client.get("/api/parcels/" + store.references["features"][0]["id"]).status_code == 404


def test_authentication_cookie_csrf_logout(client, harness):
    assert client.get("/api/me").json() == {"user": None, "csrf_token": None}
    assert client.get("/api/requests").status_code == 401
    bad = client.post("/api/login", json={"username": "nobody", "password": secrets.token_hex(20)})
    assert bad.status_code == 401
    result = client.post("/api/login", json={"username": "test-reviewer", "password": harness[1]})
    assert result.status_code == 200
    assert "httponly" in result.headers["set-cookie"].lower()
    assert "samesite=strict" in result.headers["set-cookie"].lower()
    token = client.cookies.get(COOKIE_NAME)
    csrf = result.json()["csrf_token"]
    assert client.get("/api/me").json() == result.json()
    assert client.post("/api/logout").status_code == 403
    assert client.post("/api/logout", headers={"X-CSRF-Token": "wrong"}).status_code == 403
    response = client.post("/api/logout", headers={"X-CSRF-Token": csrf})
    assert response.json() == {"ok": True}
    client.cookies.set(COOKIE_NAME, token)
    assert client.get("/api/me").json()["user"] is None
    assert client.get("/api/requests").status_code == 401


def test_hashed_secrets_expiry_rotation_and_forgery(client, harness):
    app, password = harness
    login(client, harness)
    raw = client.cookies.get(COOKIE_NAME)
    with app.state.db.connection() as conn:
        session = conn.execute("SELECT * FROM sessions WHERE token_hash=?", (token_hash(raw),)).fetchone()
        encoded = conn.execute("SELECT password_hash FROM users WHERE username='test-reviewer'").fetchone()[0]
        assert session and raw not in tuple(session)
        assert encoded.startswith("pbkdf2_sha256$600000$") and password not in encoded
        assert verify_password(password, encoded)
    login(client, harness)
    assert not app.state.db.session_user(raw), "Login must rotate/invalidate the previous session"
    raw = client.cookies.get(COOKIE_NAME)
    with app.state.db.connection(write=True) as conn:
        conn.execute("UPDATE sessions SET created_at=?,expires_at=? WHERE token_hash=?", (time.time() - 20, time.time() - 10, token_hash(raw)))
    assert client.get("/api/me").json()["user"] is None
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, "f" * 43)
    assert client.get("/api/me").json()["user"] is None
    assert client.post("/api/requests", headers={"X-CSRF-Token": csrf_for("f" * 43)}, json={}).status_code == 401


def test_password_salts_and_policy():
    password = secrets.token_urlsafe(20)
    one, two = password_hash(password), password_hash(password)
    assert one != two
    assert verify_password(password, one) and not verify_password("wrong", one)
    assert not verify_password(password, "broken")
    with pytest.raises(ValueError):
        password_hash("short")


def test_csrf_origin_and_viewer_restrictions(client, harness):
    headers = login(client, harness, "viewer")
    uid = harness[0].state.data.features[0]["id"]
    payload = {"parcel_uid": uid, "request_type": "information_request", "summary": "Research only"}
    assert client.get("/api/requests").status_code == 200
    assert client.post("/api/requests", json=payload).status_code == 403
    assert client.post("/api/requests", headers=headers, json=payload).status_code == 403
    assert client.post("/api/requests/unknown/events", headers=headers, json={"action": "start_review", "notes": "reason"}).status_code == 403
    login_payload = {"username": "test-reviewer", "password": harness[1]}
    assert client.post("/api/login", json=login_payload, headers={"Origin": "https://attacker.invalid"}).status_code == 403
    assert client.post("/api/login", json=login_payload, headers={"Origin": "null"}).status_code == 403
    assert client.post("/api/login", json=login_payload, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.get("/api/health", headers={"Host": "attacker.invalid"}).status_code == 400
    assert client.post("/api/login", json=login_payload, headers={"Origin": "http://localhost"}).status_code == 200


def test_reviewer_workflow_strict_states_and_close_evidence(client, harness):
    request, headers = new_request(client, harness)
    request_id = request["id"]
    assert request["status"] == "submitted" and request["not_legal_approval"]
    assert event(client, request_id, headers, "close_review", "review-note").status_code == 409
    assert event(client, request_id, headers, "refer_survey").status_code == 409
    assert event(client, request_id, headers, "start_review").json()["request"]["status"] == "in_review"
    assert event(client, request_id, headers, "start_review").status_code == 409
    assert event(client, request_id, headers, "request_evidence").json()["request"]["status"] == "awaiting_evidence"
    assert event(client, request_id, headers, "close_review", "review-note").status_code == 409
    assert event(client, request_id, headers, "start_review").status_code == 200
    assert event(client, request_id, headers, "refer_survey").json()["request"]["status"] == "referred_survey"
    assert event(client, request_id, headers, "start_review").status_code == 200
    assert event(client, request_id, headers, "refer_registrar").json()["request"]["status"] == "referred_registrar"
    assert event(client, request_id, headers, "start_review").status_code == 200
    assert event(client, request_id, headers, "close_review").status_code == 409
    assert event(client, request_id, headers, "close_review", "   ").status_code == 409
    closed = event(client, request_id, headers, "close_review", "Local review memo A-1")
    assert closed.json()["request"]["status"] == "closed"
    assert closed.json()["request"]["not_legal_approval"] and closed.json()["event"]["not_legal_event"]
    assert event(client, request_id, headers, "start_review").status_code == 409
    detail = client.get(f"/api/requests/{request_id}").json()
    assert len(detail["events"]) == 9
    assert detail["events"][0]["action"] == "create" and detail["events"][-1]["action"] == "close_review"
    assert client.delete(f"/api/requests/{request_id}").status_code == 405
    assert client.patch(f"/api/requests/{request_id}", json={"status": "approved"}).status_code == 405
    assert harness[0].state.db.check()["integrity"] == "ok"


def test_admin_and_authenticated_viewer_history(client, harness):
    request, headers = new_request(client, harness, "admin")
    assert event(client, request["id"], headers, "start_review").status_code == 200
    login(client, harness, "viewer")
    assert client.get(f"/api/requests/{request['id']}").status_code == 200
    assert client.get("/api/requests/unknown").status_code == 404


@pytest.mark.parametrize("change", [
    {"parcel_uid": "unknown"}, {"request_type": "approve_legal_boundary"}, {"summary": " "},
    {"summary": "x" * 2001}, {"evidence_ref": "x" * 1001}, {"status": "closed"},
    {"summary": "bad\x00text"}, {"parcel_uid": 123},
])
def test_request_validation(client, harness, change):
    headers = login(client, harness)
    payload = {"parcel_uid": harness[0].state.data.features[0]["id"], "request_type": "source_correction", "summary": "Research reason"}
    payload.update(change)
    response = client.post("/api/requests", headers=headers, json=payload)
    assert response.status_code == (404 if change == {"parcel_uid": "unknown"} else 422)


def test_plain_text_evidence_and_error_redaction(client, harness):
    headers = login(client, harness)
    payload = {"parcel_uid": harness[0].state.data.features[0]["id"], "request_type": "information_request",
               "summary": "<script>alert('no execution')</script>", "evidence_ref": "http://127.0.0.1:1/not-fetched"}
    result = client.post("/api/requests", headers=headers, json=payload)
    assert result.status_code == 201 and result.json()["summary"] == payload["summary"]
    assert result.json()["evidence_ref"] == payload["evidence_ref"]
    bad = client.post("/api/login", json={"username": "abc", "password": "SECRET" * 100})
    assert bad.status_code == 422 and "SECRET" not in bad.text
    assert client.post("/api/login", content="{", headers={"Content-Type": "application/json"}).status_code == 422
    assert client.post("/api/login", content="x" * 33000).status_code == 413
    assert client.get("/api/health").headers["x-content-type-options"] == "nosniff"
    assert "access-control-allow-origin" not in client.get("/api/manifest", headers={"Origin": "https://attacker.invalid"}).headers


def test_login_throttling(client):
    username = "unknown-" + secrets.token_hex(4)
    for _ in range(8):
        assert client.post("/api/login", json={"username": username, "password": "incorrect"}).status_code == 401
    response = client.post("/api/login", json={"username": username, "password": "incorrect"})
    assert response.status_code == 429 and response.headers["retry-after"] == "600"


def test_audit_and_event_tamper_rejection(client, harness):
    request, headers = new_request(client, harness)
    db = harness[0].state.db
    for sql in ("UPDATE audit_log SET actor='tampered'", "DELETE FROM audit_log", "UPDATE request_events SET notes='tampered'",
                "DELETE FROM request_events", "UPDATE research_requests SET summary='tampered'", "DELETE FROM research_requests"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            with db.connection(write=True) as conn:
                conn.execute(sql)
    with pytest.raises(sqlite3.IntegrityError, match="Invalid research transition"):
        with db.connection(write=True) as conn:
            conn.execute("INSERT INTO request_events(request_id,action,notes,from_status,to_status,actor,created_at) VALUES (?,?,?,?,?,?,?)",
                         (request["id"], "refer_survey", "bad transition", "submitted", "referred_survey", "test-reviewer", "now"))
    assert db.check()["integrity"] == "ok"


def test_concurrent_transition_only_once(client, harness):
    request, _ = new_request(client, harness)
    db = harness[0].state.db
    def advance(_):
        try:
            db.append_event({"username": "test-reviewer", "role": "reviewer"}, request["id"], "start_review", "Concurrent review", None)
            return "ok"
        except TransitionError:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(advance, range(2))) == ["conflict", "ok"]
    assert len(db.request_detail(request["id"])["events"]) == 2


def copy_data(tmp_path):
    directory = tmp_path / "data"
    directory.mkdir()
    for filename in CORE_FILES:
        shutil.copyfile(DATA / filename, directory / filename)
    return directory


def test_source_hashes_unchanged_during_mutations(client, harness):
    before = hashes(DATA)
    request, headers = new_request(client, harness)
    event(client, request["id"], headers, "start_review")
    event(client, request["id"], headers, "close_review", "Reviewed source note")
    client.get("/api/map")
    assert hashes(DATA) == before


def test_case_portability_and_runtime_isolation(tmp_path):
    data = copy_data(tmp_path)
    manifest = json.loads((data / "manifest.json").read_text())
    manifest["case_study"] = "Alternate-case portability test"
    (data / "manifest.json").write_text(json.dumps(manifest))
    settings = Settings(data, tmp_path / "isolated-runtime")
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert client.get("/api/health").json()["case_study"] == manifest["case_study"]
        assert client.get("/api/manifest").json()["counts"] == manifest["counts"]
        assert client.get("/api/me").json()["user"] is None
    with pytest.raises(RuntimeMismatch, match="another case"):
        with TestClient(create_app(Settings(DATA, settings.runtime_dir)), base_url="http://localhost"):
            pass
    one, two = DataStore(DATA), DataStore(data)
    assert Settings(DATA).runtime_for(one.identity) != Settings(data).runtime_for(two.identity)
    for runtime in [data, data / "runtime", data.parent]:
        with pytest.raises(ValueError, match="disjoint"):
            Settings(data, runtime).runtime_for(one.identity)


def test_missing_bad_or_changed_manifest_fails_closed(tmp_path):
    data = copy_data(tmp_path)
    manifest = json.loads((data / "manifest.json").read_text())
    del manifest["counts"]["active_parcels"]
    (data / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(DataError, match="counts"):
        DataStore(data)
    manifest["counts"]["active_parcels"] = -1
    (data / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(DataError, match="counts"):
        DataStore(data)
    (data / "manifest.json").write_text('{"case_study":"a","case_study":"b"}')
    with pytest.raises(DataError, match="Invalid JSON"):
        DataStore(data)


def test_eo_absence_asset_allowlist_and_traversal(tmp_path):
    data = copy_data(tmp_path)
    app = create_app(Settings(data, tmp_path / "runtime"))
    with TestClient(app, base_url="http://localhost") as client:
        eo = client.get("/api/eo").json()
        assert eo["status"]["state"] == "not_run" and eo["layers"]["layers"] == [] and eo["parcel_signals"]["by_uid"] == {}
        eo_dir = data / "eo"
        eo_dir.mkdir()
        status = eo["status"]
        status["files"] = ["test.png", "test.tif", "evil.html", "linked.png"]
        (eo_dir / "status.json").write_text(json.dumps(status))
        (eo_dir / "test.png").write_bytes(b"test-only PNG payload")
        (eo_dir / "test.tif").write_bytes(b"test-only TIFF payload")
        (eo_dir / "evil.html").write_text("<script>not served</script>")
        (eo_dir / "private.png").write_bytes(b"not whitelisted")
        (eo_dir / "linked.png").symlink_to(data / "manifest.json")
        assert client.get("/api/eo/assets/test.png").status_code == 200
        assert client.get("/api/eo/assets/test.tif").headers["content-disposition"].startswith("attachment")
        for filename in ["private.png", "evil.html", "linked.png", "..%2fmanifest.json", "%2e%2e%5cmanifest.json", "%252e%252e%252fmanifest.json", "missing.png"]:
            assert client.get("/api/eo/assets/" + filename).status_code == 404
        for path in ["/data/manifest.json", "/app/schema.sql", "/runtime/research.sqlite3", "/api/eo/assets/../../runtime/research.sqlite3"]:
            assert client.get(path).status_code == 404
        (eo_dir / "status.json").write_text("invalid JSON")
        assert client.get("/api/eo").status_code == 503
        assert client.get("/api/manifest").status_code == 200


def test_runtime_database_failure_is_controlled(client, harness, monkeypatch):
    def unavailable():
        raise sqlite3.OperationalError("private runtime path and diagnostic")
    monkeypatch.setattr(harness[0].state.db, "requests", unavailable)
    login(client, harness)
    response = client.get("/api/requests")
    assert response.status_code == 503 and "private runtime path" not in response.text


def test_secure_cookie_setting(tmp_path):
    app = create_app(Settings(DATA, tmp_path / "https-runtime", secure_cookie=True))
    with TestClient(app, base_url="https://localhost") as client:
        password = secrets.token_urlsafe(20)
        app.state.db.create_user("secure-user", password, "reviewer")
        response = client.post("/api/login", json={"username": "secure-user", "password": password})
        assert response.status_code == 200 and "secure" in response.headers["set-cookie"].lower()
        assert client.get("/api/me").json()["user"]["username"] == "secure-user"


def test_cli_init_check_prompted_user_and_import_dry_run(tmp_path, monkeypatch, capsys):
    from app import manage
    monkeypatch.setenv("NYERI_DATA_DIR", str(DATA))
    monkeypatch.setenv("NYERI_RUNTIME_DIR", str(tmp_path / "cli-runtime"))
    assert manage.main(["init-db"]) == 0
    assert json.loads(capsys.readouterr().out)["users_created"] == 0
    assert "*" in (tmp_path / "cli-runtime" / ".gitignore").read_text().splitlines()
    password = secrets.token_urlsafe(24)
    monkeypatch.setattr(manage.getpass, "getpass", lambda prompt: password)
    assert manage.main(["create-user", "cli-reviewer", "--role", "reviewer"]) == 0
    assert password not in capsys.readouterr().out
    assert manage.main(["check"]) == 0
    assert json.loads(capsys.readouterr().out)["checks"]["users"] == 1
    assert manage.main(["create-user", "cli-reviewer", "--role", "admin"]) == 1
    assert "already exists" in capsys.readouterr().err
    env = {**os.environ, "NYERI_RUNTIME_DIR": str(tmp_path / "subprocess-runtime")}
    command = [sys.executable, "-I", str(ROOT / "app" / "manage.py")]
    assert subprocess.run(command + ["init-db"], env=env, capture_output=True).returncode == 0
    assert subprocess.run(command + ["check"], env=env, capture_output=True).returncode == 0
    result = subprocess.run([sys.executable, "-I", str(ROOT / "deploy" / "import_postgis.py"), "--data-dir", str(DATA), "--dry-run"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["mode"] == "dry_run_no_connection"


def test_missing_ui_and_generic_error_are_controlled(tmp_path):
    app = create_app(Settings(DATA, tmp_path / "runtime", web_dir=tmp_path / "absent-web"))
    with TestClient(app, base_url="http://localhost", raise_server_exceptions=False) as client:
        assert client.get("/").status_code == 503
        def explode(*args):
            raise RuntimeError("private internal diagnostic")
        app.state.data.search = explode
        response = client.get("/api/parcels")
        assert response.status_code == 500 and "private internal" not in response.text


def test_disabled_user_and_cross_session_csrf(client, harness):
    first = login(client, harness)
    second = login(client, harness)
    assert first != second
    payload = {"parcel_uid": harness[0].state.data.features[0]["id"], "request_type": "information_request", "summary": "Review note"}
    assert client.post("/api/requests", headers=first, json=payload).status_code == 403
    db = harness[0].state.db
    try:
        with db.connection(write=True) as conn:
            conn.execute("UPDATE users SET enabled=0 WHERE username='test-reviewer'")
        assert client.get("/api/me").json()["user"] is None
        assert client.post("/api/requests", headers=second, json=payload).status_code == 401
    finally:
        with db.connection(write=True) as conn:
            conn.execute("UPDATE users SET enabled=1 WHERE username='test-reviewer'")


def test_event_validation_and_unknown_request(client, harness):
    request, headers = new_request(client, harness)
    assert event(client, "unknown", headers, "start_review").status_code == 404
    assert event(client, request["id"], headers, "approve_legal_boundary").status_code == 422
    response = client.post(f"/api/requests/{request['id']}/events", headers=headers,
                           json={"action": "start_review", "notes": " ", "evidence_ref": "some evidence"})
    assert response.status_code == 422
    reference_uid = harness[0].state.data.references["features"][0]["id"]
    assert client.post("/api/requests", headers=headers, json={"parcel_uid": reference_uid, "request_type": "source_correction", "summary": "Reference only"}).status_code == 404


def test_audit_chain_detects_offline_edit(tmp_path):
    store = DataStore(DATA)
    db = RuntimeDB(tmp_path / "runtime", store.identity)
    db.initialize()
    db.create_user("audit-user", secrets.token_urlsafe(24), "reviewer")
    with db.connection(write=True) as conn:
        # Simulate a disk owner bypassing the SQL trigger, in this disposable runtime only.
        conn.execute("DROP TRIGGER immutable_audit_update")
        conn.execute("UPDATE audit_log SET actor='changed-offline'")
    with pytest.raises(RuntimeMismatch, match="hash-chain"):
        db.check()


def test_transient_loopback_server(tmp_path):
    import socket
    import urllib.error
    import urllib.request
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {**os.environ, "NYERI_DATA_DIR": str(DATA), "NYERI_RUNTIME_DIR": str(tmp_path / "server-runtime")}
    proc = subprocess.Popen([sys.executable, "-I", str(ROOT / "app" / "manage.py"), "serve", "--port", str(port)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as response:
                    assert json.load(response)["status"] == "ok"
                    break
            except urllib.error.URLError:
                if proc.poll() is not None:
                    pytest.fail(proc.communicate()[0])
                time.sleep(0.1)
        else:
            pytest.fail("Loopback server did not become ready")
        if (ROOT / "web" / "index.html").is_file():
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
                assert response.status == 200 and "text/html" in response.headers["Content-Type"]
    finally:
        proc.terminate()
        try:
            output = proc.communicate(timeout=10)[0]
        except subprocess.TimeoutExpired:
            proc.kill()
            output = proc.communicate()[0]
        assert "127.0.0.1:" in output
