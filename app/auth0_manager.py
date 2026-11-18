"""Auth0 OIDC through Authlib, with browser-bound server-side transactions."""
import logging,re,secrets,time
from urllib.parse import urlsplit
from authlib.integrations.starlette_client import OAuth
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse
from app.security import new_token
from app.auth0_config import IdentityDenied,identity_policy
from app.auth0_store import PgOidcStore,FLOW_SECONDS

FLOW_COOKIE='__Host-portal_oidc'
TOKEN_PATTERN=re.compile(r'[A-Za-z0-9_-]{43}')
logger=logging.getLogger(__name__)
logging.getLogger('authlib').setLevel(logging.WARNING)

class Auth0Manager:
    def __init__(self,registry,config,public_url,session_seconds):
        self.config=config.validate();self.public_url=public_url;self.session_seconds=session_seconds
        self.store=PgOidcStore(registry);self.ready=False
        self.oauth=OAuth(cache=self.store.cache)
        self.client=self.oauth.register('auth0',client_id=config.client_id,client_secret=config.client_secret,
            server_metadata_url=config.discovery_url,
            client_kwargs={'scope':'openid profile email','code_challenge_method':'S256','timeout':20,'trust_env':False})

    async def initialize(self):
        await run_in_threadpool(self.store.validate_schema,self.config)
        await self.checked_metadata();self.ready=True

    async def checked_metadata(self):
        metadata=await self.client.load_server_metadata()
        if metadata.get('issuer')!=self.config.issuer:raise IdentityDenied('configuration_required')
        for name in ['authorization_endpoint','token_endpoint','jwks_uri','end_session_endpoint']:
            value=metadata.get(name);p=urlsplit(value or '')
            if p.scheme!='https' or p.netloc!=self.config.domain or p.username or p.fragment:raise IdentityDenied('configuration_required')
        if 'RS256' not in metadata.get('id_token_signing_alg_values_supported',[]):raise IdentityDenied('configuration_required')
        # Limit signature algorithms rather than inheriting every advertised option.
        self.client.server_metadata['id_token_signing_alg_values_supported']=['RS256']
        return metadata

    def binding(self,request):
        value=request.cookies.get(FLOW_COOKIE)
        return value if isinstance(value,str) and TOKEN_PATTERN.fullmatch(value) else new_token()

    def set_binding(self,response,binding):
        response.set_cookie(FLOW_COOKIE,binding,max_age=FLOW_SECONDS,httponly=True,secure=True,samesite='lax',path='/')

    def failed(self,reason='authentication_failed'):
        allowed={'authentication_failed','email_verification_required','invalid_transaction','configuration_required','logout_unconfirmed'}
        return RedirectResponse(self.public_url+'/signin?auth_error='+(reason if reason in allowed else 'authentication_failed'),status_code=303)

    async def begin(self,request,signup=False):
        if not self.ready:raise IdentityDenied('configuration_required')
        await self.checked_metadata();state=new_token();binding=self.binding(request);nonce=new_token()
        previous=request.cookies.get('research_session')
        if not isinstance(previous,str) or not TOKEN_PATTERN.fullmatch(previous):previous=None
        await run_in_threadpool(self.store.begin_flow,state,binding,nonce,previous)
        request.scope['session']={}
        try:
            response=await self.client.authorize_redirect(request,self.public_url+'/auth/callback',
                state=state,nonce=nonce,code_verifier=secrets.token_urlsafe(64),response_mode='query',
                prompt='login',**({'screen_hint':'signup'} if signup else {}))
            self.set_binding(response,binding);return response
        except Exception:
            await run_in_threadpool(self.store.abandon_flow,state,binding)
            await self.store.cache.delete('_state_auth0_'+state)
            raise

    async def callback(self,request):
        state=request.query_params.get('state');binding=request.cookies.get(FLOW_COOKIE);flow=None
        try:
            if len(request.query_params.getlist('state'))!=1 or not isinstance(state,str) or not TOKEN_PATTERN.fullmatch(state):raise IdentityDenied('invalid_transaction')
            if not isinstance(binding,str) or not TOKEN_PATTERN.fullmatch(binding):raise IdentityDenied('invalid_transaction')
            flow=await run_in_threadpool(self.store.consume_flow,state,binding)
            code=request.query_params.get('code')
            if request.query_params.get('error') or len(request.query_params.getlist('code'))!=1 or not isinstance(code,str) or not 1<=len(code)<=2048:raise IdentityDenied()
            await self.checked_metadata()
            # Restore Authlib's browser marker only after verifying the opaque
            # browser-binding cookie against the atomically consumed server flow.
            request.scope['session']={'_state_auth0_'+state:{'exp':flow['expires_at']}}
            token=await self.client.authorize_access_token(request,leeway=30,claims_options={
                'iss':{'essential':True,'values':[self.config.issuer]},'sub':{'essential':True},
                'aud':{'essential':True},'exp':{'essential':True},'iat':{'essential':True},'nonce':{'essential':True}})
            from authlib.oidc.core import UserInfo
            claims=token.get('userinfo') if isinstance(token,dict) else None
            if not isinstance(claims,UserInfo) or not isinstance(token.get('id_token'),str):raise IdentityDenied()
            identity=identity_policy(claims,self.config,flow['nonce'])
            raw,user,seconds=await run_in_threadpool(self.store.issue_session,identity,self.session_seconds,flow['previous_session_hash'])
            response=RedirectResponse(self.public_url+'/workspace',status_code=303)
            response.set_cookie('research_session',raw,max_age=seconds,httponly=True,secure=True,samesite='strict',path='/')
            return response
        except IdentityDenied as exc:return self.failed(exc.reason)
        except Exception as exc:
            logger.warning('Managed callback failed (%s)',type(exc).__name__)
            return self.failed()
        finally:
            if flow is not None:
                try:await self.store.cache.delete('_state_auth0_'+state)
                except Exception as exc:logger.warning('Managed transaction cleanup failed (%s)',type(exc).__name__)
    async def clear_browser_flows(self,request,response):
        old_binding=request.cookies.get(FLOW_COOKIE)
        response.delete_cookie(FLOW_COOKIE,path='/',httponly=True,secure=True,samesite='lax')
        if isinstance(old_binding,str) and TOKEN_PATTERN.fullmatch(old_binding):
            await run_in_threadpool(self.store.cancel_browser_flows,old_binding)

    async def prepare_logout(self,request,response):
        await self.clear_browser_flows(request,response)
        await self.checked_metadata();binding=new_token();state=new_token();nonce=new_token()
        await run_in_threadpool(self.store.begin_flow,state,binding,nonce,None,'logout')
        result=await self.client.create_logout_url(post_logout_redirect_uri=self.public_url+'/auth/logged-out',
            client_id=self.config.client_id,state=state)
        self.set_binding(response,binding)
        return result['url']

    async def finish_logout(self,request):
        state=request.query_params.get('state');binding=request.cookies.get(FLOW_COOKIE)
        try:
            if len(request.query_params.getlist('state'))!=1 or not isinstance(state,str) or not TOKEN_PATTERN.fullmatch(state):raise IdentityDenied()
            if not isinstance(binding,str) or not TOKEN_PATTERN.fullmatch(binding):raise IdentityDenied()
            await run_in_threadpool(self.store.consume_flow,state,binding,'logout')
            if request.query_params.get('error'):return self.failed('logout_unconfirmed')
            return RedirectResponse(self.public_url+'/',status_code=303)
        except Exception as exc:
            logger.warning('Managed logout confirmation failed (%s)',type(exc).__name__)
            return self.failed('logout_unconfirmed')
