"""Private app and real PostGIS tests, run only against a dedicated fixture database."""
from pathlib import Path
import os,sys,secrets,json
import pytest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
pytestmark=pytest.mark.skipif(not os.getenv('PG_FULLSTACK_TEST_DSN'),reason='Dedicated PostGIS integration fixture not configured')


def test_real_postgis_private_api():
    from app.pg_store import make_pool,PgStore,dataset_identity
    from app.pg_runtime import PgRuntime
    from app.data import DataStore
    from app.config import Settings
    from app.main import create_app
    from fastapi.testclient import TestClient
    dsn=os.environ['PG_FULLSTACK_TEST_DSN'];app_dsn=os.environ.get('PG_APP_TEST_DSN',dsn)
    identity=dataset_identity(DataStore(ROOT/'data'))
    pool=make_pool(dsn);pool.open();runtime=PgRuntime(pool,identity)
    user='private_'+secrets.token_hex(5);password=secrets.token_urlsafe(24)
    runtime.create_user(user,password,'reviewer')
    viewer='viewer_'+secrets.token_hex(5);vp=secrets.token_urlsafe(24);runtime.create_user(viewer,vp,'viewer')
    settings=Settings(data_dir=ROOT/'data',backend='postgis',database_url=app_dsn,require_login=True)
    with TestClient(create_app(settings),base_url='http://127.0.0.1') as client:
        health=client.get('/api/health').json();assert health['authentication_required'] is True and 'case_study' not in health
        paths=['/api/manifest','/api/map','/api/parcels','/api/gazetteer','/api/eo','/api/methodology','/api/evidence','/api/integrations','/api/requests','/api/eo/assets/rgb_2020.png','/api/evidence/files/summary.json']
        for path in paths:assert client.get(path).status_code==401,path
        assert client.get('/Open%20offline%20app.html').status_code==404
        assert client.get('/data/parcels.geojson').status_code==404
        assert client.get('/openapi.json').status_code==404
        login=client.post('/api/login',json={'username':user,'password':password});assert login.status_code==200
        token=login.json()['csrf_token'];headers={'X-CSRF-Token':token}
        mapdata=client.get('/api/map').json()
        assert len(mapdata['parcels']['features'])==3088 and len(mapdata['observations']['features'])==598
        uid=mapdata['parcels']['features'][0]['id'];assert client.get('/api/parcels/'+uid).json()['feature']['id']==uid
        assert client.get('/api/parcels',params={'q':uid}).json()['total']==1
        bbox=client.get('/api/manifest').json()['bbox_wgs84']
        assert client.get('/api/parcels',params={'bbox':','.join(map(str,bbox))}).json()['total']==3088
        assert len(client.get('/api/gazetteer').json()['entities'])==16
        assert client.get('/api/eo/assets/rgb_2020.png').headers['content-type'].startswith('image/png')
        assert client.get('/api/evidence').json()['validation']['metrics'] is None
        assert any(i['state']=='connected' for i in client.get('/api/integrations').json()['items'] if i['id']=='postgis')
        body={'parcel_uid':uid,'request_type':'boundary_discrepancy','summary':'Synthetic full-stack test only'}
        assert client.post('/api/requests',json=body).status_code==403
        r=client.post('/api/requests',json=body,headers=headers);assert r.status_code==201
        rid=r.json()['id'];endpoint=f'/api/requests/{rid}/events'
        assert client.post(endpoint,json={'action':'start_review','notes':'Synthetic test'},headers=headers).status_code==200
        assert client.post(endpoint,json={'action':'close_review','notes':'Synthetic close'},headers=headers).status_code==409
        assert client.post(endpoint,json={'action':'close_review','notes':'Synthetic close','evidence_ref':'Test only'},headers=headers).status_code==200
        assert len(client.get('/api/requests/'+rid).json()['events'])==3
        assert client.post('/api/logout',headers=headers).status_code==200
        assert client.get('/api/map').status_code==401
        client.post('/api/login',json={'username':viewer,'password':vp})
        assert client.post('/api/requests',json=body,headers={'X-CSRF-Token':client.get('/api/me').json()['csrf_token']}).status_code==403
    # Connection restart retains sessions and ledger: no ephemeral SQLite state.
    fresh=PgRuntime(pool,identity);assert fresh.request_detail(rid)['request']['status']=='closed'
    assert fresh.check()['integrity']=='ok';pool.close()


def test_hosted_settings_fail_closed():
    from app.config import Settings
    with pytest.raises(ValueError):Settings(ROOT/'data',mode='hosted').validate()
    with pytest.raises(ValueError):Settings(ROOT/'data',mode='hosted',backend='postgis',database_url='postgresql://localhost/db',public_url='https://example.com',require_login=True,secure_cookie=True).validate()
    s=Settings(ROOT/'data',mode='hosted',backend='postgis',database_url='postgresql://user:password@example.com/db?sslmode=verify-full&sslrootcert=system',public_url='https://example.com',require_login=True,secure_cookie=True)
    assert s.validate() is s and 'password' not in repr(s)


def test_hosted_origin_and_secure_cookie_proxy_simulation(monkeypatch):
    # HTTPS request/proxy behavior is simulated; DB queries still use real PostGIS.
    # This does not claim remote certificate/network validation.
    from app import pg_store
    from app.pg_runtime import PgRuntime
    from app.data import DataStore
    from app.config import Settings
    from app.main import create_app
    from fastapi.testclient import TestClient
    make=pg_store.make_pool;dsn=os.environ['PG_FULLSTACK_TEST_DSN'];pool=make(dsn);pool.open()
    db=PgRuntime(pool,pg_store.dataset_identity(DataStore(ROOT/'data')))
    username='https_'+secrets.token_hex(5);password=secrets.token_urlsafe(24);db.create_user(username,password,'reviewer');pool.close()
    monkeypatch.setattr(pg_store,'make_pool',lambda configured:make(os.environ['PG_APP_TEST_DSN']))
    s=Settings(ROOT/'data',mode='hosted',backend='postgis',database_url='postgresql://example.invalid/db?sslmode=verify-full&sslrootcert=system',public_url='https://research.example',require_login=True,secure_cookie=True)
    with TestClient(create_app(s),base_url='https://research.example') as client:
        assert client.get('/api/health').status_code==200
        r=client.post('/api/login',json={'username':username,'password':password},headers={'Origin':'https://research.example'})
        assert r.status_code==200 and 'Secure' in r.headers['set-cookie'] and 'HttpOnly' in r.headers['set-cookie']
        assert client.get('/api/map').status_code==200
        assert client.get('/api/health',headers={'Host':'attacker.example'}).status_code==400
        assert client.post('/api/logout',headers={'Origin':'https://attacker.example','X-CSRF-Token':r.json()['csrf_token']}).status_code==403
        assert client.post('/api/logout',headers={'Origin':'https://research.example','X-CSRF-Token':r.json()['csrf_token']}).status_code==200
        assert client.get('/api/health').headers['strict-transport-security']=='max-age=31536000'


def test_owner_role_rejected_for_web_startup():
    from app.pg_store import make_pool,PgStore,dataset_identity
    from app.data import DataStore,DataError
    pool=make_pool(os.environ['PG_FULLSTACK_TEST_DSN']);pool.open()
    try:
        with pytest.raises(DataError):PgStore(pool,dataset_identity(DataStore(ROOT/'data')),ROOT/'data')
    finally:pool.close()


def test_global_login_budget_covers_rotating_names():
    from app.pg_store import make_pool,dataset_identity
    from app.pg_runtime import PgRuntime
    from app.runtime import LoginError,RateLimited
    from app.data import DataStore
    pool=make_pool(os.environ['PG_FULLSTACK_TEST_DSN']);pool.open();db=PgRuntime(pool,dataset_identity(DataStore(ROOT/'data')))
    try:
        with pool.connection() as c:c.execute('DELETE FROM research_auth.login_budget')
        for _ in range(20):
            with pytest.raises(LoginError):db.login('unknown_'+secrets.token_hex(8),'synthetic password',3600)
        with pytest.raises(RateLimited):db.login('fresh_rotating_username','synthetic password',3600)
        with pool.connection() as c:
            assert c.execute("SELECT attempt_count FROM research_auth.login_budget WHERE bucket='minute'").fetchone()['attempt_count']==20
    finally:
        with pool.connection() as c:c.execute('DELETE FROM research_auth.login_budget')
        pool.close()


def test_web_role_cannot_modify_source_or_provision_users():
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(os.environ['PG_APP_TEST_DSN'],row_factory=dict_row) as conn:
        assert conn.execute("SELECT has_table_privilege(current_user,'research_data.parcels','UPDATE') AS allowed").fetchone()['allowed'] is False
        assert conn.execute("SELECT has_table_privilege(current_user,'research_auth.users','INSERT') AS allowed").fetchone()['allowed'] is False
        assert conn.execute("SELECT has_table_privilege(current_user,'research_auth.request_events','DELETE') AS allowed").fetchone()['allowed'] is False
