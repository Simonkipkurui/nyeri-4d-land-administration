"""Synthetic local OIDC tests using Authlib itself; no real Auth0 account or network."""
import asyncio,base64,hashlib,time
from types import SimpleNamespace
from urllib.parse import urlencode,urlsplit,parse_qs
import httpx2
from joserfc import jwt
from joserfc.jwk import RSAKey
from starlette.requests import Request
from app.auth0_config import Auth0Config,IdentityDenied,canonical_username,identity_policy
from app.auth0_manager import Auth0Manager,FLOW_COOKIE
from app.security import new_token

CONFIG=Auth0Config(True,'fixture.eu.auth0.com','fixture_client_012345','synthetic_fixture_secret_0123456789')
KEY=RSAKey.generate_key(2048,parameters={'kid':'fixture-key'})

def request(path,query=None,binding=None):
    headers=[(b'host',b'portal.test')]
    if binding:headers.append((b'cookie',(FLOW_COOKIE+'='+binding).encode()))
    return Request({'type':'http','method':'GET','scheme':'https','server':('portal.test',443),
        'client':('192.0.2.1',1234),'path':path,'root_path':'','query_string':urlencode(query or {}).encode(),'headers':headers})

class Cache:
    def __init__(self):self.data={}
    async def set(self,key,value,timeout):self.data[key]=value
    async def get(self,key):return self.data.get(key)
    async def delete(self,key):self.data.pop(key,None)

class Store:
    def __init__(self):self.cache=Cache();self.flows={};self.issued=[];self.cancelled=[]
    def begin_flow(self,state,binding,nonce,previous=None,purpose='login'):
        self.flows[state,binding,purpose]={'nonce':nonce,'previous_session_hash':None,'expires_at':time.time()+600}
        return time.time()+600
    def consume_flow(self,state,binding,purpose='login'):
        row=self.flows.pop((state,binding,purpose),None)
        if not row:raise IdentityDenied('invalid_transaction')
        return row
    def abandon_flow(self,state,binding):self.flows.pop((state,binding,'login'),None)
    def cancel_browser_flows(self,binding):
        self.cancelled.append(binding)
        self.flows={k:v for k,v in self.flows.items() if k[1]!=binding}
    def issue_session(self,identity,lifetime,previous):
        self.issued.append(identity)
        return new_token(),{'username':identity['username'],'role':'viewer','display_name':identity['display_name']},300

class Harness:
    def __init__(self,changes=None):
        self.changes=changes or {};self.authorize={};self.token_calls=0
        self.manager=Auth0Manager(SimpleNamespace(auth=None),CONFIG,'https://portal.test',3600)
        self.store=Store();self.manager.store=self.store;self.manager.client.framework.cache=self.store.cache
        self.manager.client.client_kwargs['transport']=httpx2.MockTransport(self.transport)
        self.manager.ready=True
    def transport(self,r):
        if r.url.path=='/.well-known/openid-configuration':
            return httpx2.Response(200,json={'issuer':CONFIG.issuer,'authorization_endpoint':CONFIG.issuer+'authorize',
                'token_endpoint':CONFIG.issuer+'oauth/token','jwks_uri':CONFIG.issuer+'.well-known/jwks.json',
                'end_session_endpoint':CONFIG.issuer+'oidc/logout','id_token_signing_alg_values_supported':['RS256','HS256']})
        if r.url.path=='/.well-known/jwks.json':return httpx2.Response(200,json={'keys':[KEY.as_dict(private=False)]})
        if r.url.path=='/oauth/token':
            self.token_calls+=1;body=parse_qs(r.content.decode());verifier=body['code_verifier'][0]
            challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
            assert challenge==self.authorize['code_challenge'][0]
            assert body['redirect_uri']==['https://portal.test/auth/callback']
            claims={'iss':CONFIG.issuer,'aud':CONFIG.client_id,'sub':'auth0|fixture-user','iat':int(time.time()),
                'exp':int(time.time())+300,'nonce':self.authorize['nonce'][0],'email':'viewer@example.invalid',
                'email_verified':True,'name':'Fixture viewer','roles':['admin']}
            claims.update(self.changes)
            token=jwt.encode({'alg':'RS256','kid':'fixture-key'},claims,KEY)
            return httpx2.Response(200,json={'access_token':'synthetic-access','token_type':'Bearer','id_token':token})
        raise AssertionError('Unexpected fixture network URL')
    async def start(self,signup=True):
        r=await self.manager.begin(request('/auth/signup' if signup else '/auth/login'),signup)
        self.authorize=parse_qs(urlsplit(r.headers['location']).query)
        self.state=self.authorize['state'][0]
        self.binding=r.headers['set-cookie'].split(';')[0].split('=',1)[1]
        return r
    async def callback(self,binding=None,state=None):
        return await self.manager.callback(request('/auth/callback',{'state':state or self.state,'code':'synthetic-code'},binding or self.binding))

def test_actual_authlib_pkce_and_verified_callback():
    async def scenario():
        h=Harness();start=await h.start()
        assert h.authorize['screen_hint']==['signup']
        assert h.authorize['code_challenge_method']==['S256']
        assert 'code_verifier' not in h.authorize
        cookie=start.headers['set-cookie'];assert 'HttpOnly' in cookie and 'Secure' in cookie and 'SameSite=lax' in cookie
        r=await h.callback();assert r.headers['location']=='https://portal.test/workspace'
        assert len(h.store.issued)==1 and h.store.issued[0]['username'].startswith('oidc_')
        assert 'role' not in h.store.issued[0] and 'roles' not in h.store.issued[0]
        assert 'SameSite=strict' in r.headers['set-cookie']
        assert not h.store.cache.data
    asyncio.run(scenario())


def test_wrong_browser_and_replay_are_denied_before_exchange():
    async def scenario():
        h=Harness();await h.start()
        bad=await h.callback(binding=new_token())
        assert 'invalid_transaction' in bad.headers['location'] and h.token_calls==0
        assert h.store.cache.data # Wrong browser cannot delete another flow's cache.
        good=await h.callback();assert good.headers['location']=='https://portal.test/workspace'
        replay=await h.callback();assert 'invalid_transaction' in replay.headers['location'] and h.token_calls==1
    asyncio.run(scenario())


def test_authlib_and_policy_reject_invalid_signed_claims():
    for changes in [{'email_verified':False},{'email_verified':'true'},{'email':None},
                    {'iss':'https://different.auth0.com/'},{'aud':'different-client'},
                    {'nonce':'wrong-nonce'},{'nonce':'wrong-nonce','nonce_supported':False},
                    {'exp':int(time.time())-10},{'iat':int(time.time())+600}]:
        async def scenario():
            h=Harness(changes);await h.start();r=await h.callback()
            assert 'auth_error=' in r.headers['location'] and not h.store.issued
            assert not h.store.flows and not h.store.cache.data
        asyncio.run(scenario())


def test_invalid_signature_is_denied():
    async def scenario():
        h=Harness();original=h.transport
        def transport(req):
            response=original(req)
            if req.url.path=='/oauth/token':
                payload=response.json();token=payload['id_token'];header,body,signature=token.split('.')
                signature=('A' if signature[0]!='A' else 'B')+signature[1:]
                payload['id_token']='.'.join([header,body,signature]);return httpx2.Response(200,json=payload)
            return response
        h.manager.client.client_kwargs['transport']=httpx2.MockTransport(transport)
        await h.start();r=await h.callback();assert 'auth_error=' in r.headers['location'] and not h.store.issued
    asyncio.run(scenario())


def test_local_password_path_denies_managed_flag_even_with_matching_password():
    from contextlib import contextmanager
    from unittest.mock import patch
    from app.pg_runtime import PgRuntime
    from app.runtime import LoginError
    row={'username':'fixture_managed','role':'viewer','enabled':True,'local_login_allowed':False,'password_hash':'fixture-hash'}
    class Connection:
        def execute(self,sql,params=()):
            result={'locked':False} if 'pg_try_advisory' in sql else row if sql.startswith('SELECT * FROM research_auth.users') else None
            assert not sql.startswith('INSERT INTO research_auth.sessions')
            return SimpleNamespace(fetchone=lambda:result)
    auth=object.__new__(PgRuntime)
    @contextmanager
    def connection(write=False):yield Connection()
    auth.connection=connection;auth._login_budget=lambda:None;auth._failures=lambda *args:0;auth._audit=lambda *args:None
    with patch('app.pg_runtime.verify_password',return_value=True):
        try:auth.login('fixture_managed','matching-fixture-password',60)
        except LoginError:pass
        else:raise AssertionError('Managed account used local password authentication')


def test_no_email_based_identity_merging_or_role_input():
    assert canonical_username(CONFIG.issuer,'auth0|one')!=canonical_username(CONFIG.issuer,'auth0|two')
    assert canonical_username(CONFIG.issuer,'auth0|one')!=canonical_username('https://other.auth0.com/','auth0|one')
    assert len(canonical_username(CONFIG.issuer,'auth0|one'))==53


def test_logout_rotates_binding_invalidates_pending_flows_and_checks_error():
    from starlette.responses import Response
    async def scenario():
        h=Harness();await h.start();old=h.binding
        response=Response();url=await h.manager.prepare_logout(request('/api/logout',binding=old),response)
        assert old in h.store.cancelled and not any(k[1]==old for k in h.store.flows)
        params=parse_qs(urlsplit(url).query);assert params['client_id']==[CONFIG.client_id]
        assert params['post_logout_redirect_uri']==['https://portal.test/auth/logged-out']
        assert 'id_token_hint' not in params
        cookies=response.headers.getlist('set-cookie');new=[c for c in cookies if 'Max-Age=600' in c][0].split(';')[0].split('=',1)[1]
        assert new!=old
        r=await h.manager.finish_logout(request('/auth/logged-out',{'state':params['state'][0],'error':'provider-error'},new))
        assert 'logout_unconfirmed' in r.headers['location']
    asyncio.run(scenario())

