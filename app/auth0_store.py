"""Server-side OAuth transactions and constrained managed-user sessions in Postgres."""
import hashlib,json,secrets,time
from starlette.concurrency import run_in_threadpool
from app.security import new_token,token_hash,password_hash
from app.runtime import RateLimited
from app.auth0_config import IdentityDenied

FLOW_SECONDS=600

def key_hash(value):return hashlib.sha256(value.encode()).hexdigest()

class PgOAuthCache:
    def __init__(self,runtime):self.runtime=runtime
    async def get(self,key):return await run_in_threadpool(self._get,key)
    async def set(self,key,value,timeout=None):return await run_in_threadpool(self._set,key,value,timeout)
    async def delete(self,key):return await run_in_threadpool(self._delete,key)
    def checked(self,key):
        if not isinstance(key,str) or not key.startswith('_state_auth0_') or len(key)>200:raise IdentityDenied()
        return key_hash(key)
    def _get(self,key):
        with self.runtime.connection() as conn:
            row=conn.execute('SELECT body FROM research_auth.portal_oidc_cache WHERE key_hash=%s AND expires_at>%s',(self.checked(key),time.time())).fetchone()
        return row['body'] if row else None
    def _set(self,key,value,timeout):
        if not isinstance(value,str) or len(value.encode())>32768:raise IdentityDenied()
        seconds=min(FLOW_SECONDS,max(1,int(timeout or FLOW_SECONDS)))
        with self.runtime.connection(write=True) as conn:
            conn.execute('INSERT INTO research_auth.portal_oidc_cache(key_hash,body,expires_at) VALUES(%s,%s,%s) ON CONFLICT(key_hash) DO UPDATE SET body=EXCLUDED.body,expires_at=EXCLUDED.expires_at',(self.checked(key),value,time.time()+seconds))
    def _delete(self,key):
        with self.runtime.connection(write=True) as conn:conn.execute('DELETE FROM research_auth.portal_oidc_cache WHERE key_hash=%s',(self.checked(key),))

class PgOidcStore:
    def __init__(self,registry):self.registry=registry;self.auth=registry.auth;self.cache=PgOAuthCache(self.auth)
    def validate_schema(self,config):
        with self.auth.connection() as conn:
            metadata={r['key']:r['value'] for r in conn.execute("SELECT key,value FROM research_auth.metadata WHERE key IN ('portal_oidc_version','portal_oidc_issuer')").fetchall()}
            if metadata!={'portal_oidc_version':'1','portal_oidc_issuer':config.issuer}:raise IdentityDenied('configuration_required')
            rights=conn.execute("""SELECT has_function_privilege(current_user,'research_auth.enroll_oidc_identity(text,text,text,text,text)','EXECUTE') AS enroll,
                has_table_privilege(current_user,'research_auth.portal_oidc_identities','SELECT') AS read_identity,
                has_table_privilege(current_user,'research_auth.portal_oidc_identities','INSERT,UPDATE,DELETE,TRUNCATE') AS mutate_identity""").fetchone()
            if not rights or not rights['enroll'] or not rights['read_identity'] or rights['mutate_identity']:raise IdentityDenied('configuration_required')
        for study in self.registry.studies.values():
            with study.runtime.connection() as conn:
                reader=conn.execute("SELECT role,enabled FROM research_auth.users WHERE username='portal_reader'").fetchone()
            if not reader or reader['role']!='viewer' or not reader['enabled']:raise IdentityDenied('configuration_required')

    def budget(self,kind,binding):
        allowed=True;now=time.time()
        limits=[(kind+'_'+key_hash(binding)+'_minute',60,6),(kind+'_'+key_hash(binding)+'_hour',3600,30),
                (kind+'_minute',60,60),(kind+'_hour',3600,600)]
        with self.auth.connection(write=True) as conn:
            conn.execute('DELETE FROM research_auth.portal_oidc_budget WHERE window_start<=%s',(now-3600,))
            for bucket,window,maximum in limits:
                row=conn.execute("""INSERT INTO research_auth.portal_oidc_budget(bucket,window_start,attempt_count)
                    VALUES(%s,%s,1) ON CONFLICT(bucket) DO UPDATE SET
                    window_start=CASE WHEN portal_oidc_budget.window_start<=%s THEN EXCLUDED.window_start ELSE portal_oidc_budget.window_start END,
                    attempt_count=CASE WHEN portal_oidc_budget.window_start<=%s THEN 1 ELSE portal_oidc_budget.attempt_count+1 END
                    WHERE portal_oidc_budget.window_start<=%s OR portal_oidc_budget.attempt_count<%s RETURNING attempt_count""",
                    (bucket,now,now-window,now-window,now-window,maximum)).fetchone()
                if not row:raise RateLimited('Managed login request limit reached')
        if not allowed:raise RateLimited('Managed login request limit reached')

    def begin_flow(self,state,binding,nonce,previous_token=None,purpose='login'):
        if purpose not in {'login','logout'}:raise IdentityDenied()
        if purpose=='login':self.budget('start',binding)
        now=time.time();previous=token_hash(previous_token) if previous_token else None
        with self.auth.connection(write=True) as conn:
            conn.execute('DELETE FROM research_auth.portal_oidc_flows WHERE expires_at<=%s',(now,))
            conn.execute('DELETE FROM research_auth.portal_oidc_cache WHERE expires_at<=%s',(now,))
            conn.execute('INSERT INTO research_auth.portal_oidc_flows(state_hash,binding_hash,nonce,previous_session_hash,expires_at,purpose) VALUES(%s,%s,%s,%s,%s,%s)',(key_hash(state),key_hash(binding),nonce,previous,now+FLOW_SECONDS,purpose))
        return now+FLOW_SECONDS

    def consume_flow(self,state,binding,purpose='login'):
        # Invalid callbacks cannot spend the legitimate start/logout quota.
        with self.auth.connection(write=True) as conn:
            row=conn.execute('DELETE FROM research_auth.portal_oidc_flows WHERE state_hash=%s AND binding_hash=%s AND purpose=%s AND expires_at>%s RETURNING nonce,previous_session_hash,expires_at',(key_hash(state),key_hash(binding),purpose,time.time())).fetchone()
        if not row:raise IdentityDenied('invalid_transaction')
        return row

    def cancel_browser_flows(self,binding):
        with self.auth.connection(write=True) as conn:
            conn.execute('DELETE FROM research_auth.portal_oidc_flows WHERE binding_hash=%s',(key_hash(binding),))

    def abandon_flow(self,state,binding):
        with self.auth.connection(write=True) as conn:conn.execute('DELETE FROM research_auth.portal_oidc_flows WHERE state_hash=%s AND binding_hash=%s',(key_hash(state),key_hash(binding)))
    def issue_session(self,identity,lifetime,previous_hash=None):
        unused_hash=password_hash(secrets.token_urlsafe(64));now=time.time();expiry=min(now+min(lifetime,3600),identity['expires_at'])
        if expiry<=now:raise IdentityDenied()
        raw=new_token()
        with self.auth.connection(write=True) as conn:
            user=conn.execute('SELECT * FROM research_auth.enroll_oidc_identity(%s,%s,%s,%s,%s)',(identity['issuer'],identity['subject'],identity['email'],identity['display_name'],unused_hash)).fetchone()
            if not user or user['username']!=identity['username'] or user['role'] not in {'viewer','reviewer','admin'}:raise IdentityDenied()
            if user['new_identity'] and user['role']!='viewer':raise IdentityDenied()
            if previous_hash:conn.execute('DELETE FROM research_auth.sessions WHERE token_hash=%s',(previous_hash,))
            conn.execute('INSERT INTO research_auth.sessions(token_hash,username,created_at,expires_at) VALUES(%s,%s,%s,%s)',(token_hash(raw),user['username'],now,expiry))
            conn.execute('INSERT INTO research_auth.portal_oidc_sessions(token_hash,issuer,subject) VALUES(%s,%s,%s)',(token_hash(raw),identity['issuer'],identity['subject']))
            self.auth._audit(conn,user['username'],'managed_signup' if user['new_identity'] else 'managed_login',user['username'],{'provider':'auth0','issuer':identity['issuer']})
        return raw,{'username':user['username'],'role':user['role'],'display_name':user['display_name']},max(1,int(expiry-now))

    def profile(self,token):
        if not isinstance(token,str):return None
        with self.auth.connection() as conn:
            row=conn.execute('SELECT i.display_name FROM research_auth.portal_oidc_sessions s JOIN research_auth.portal_oidc_identities i ON i.issuer=s.issuer AND i.subject=s.subject WHERE s.token_hash=%s',(token_hash(token),)).fetchone()
        return {'display_name':row['display_name'],'authentication_provider':'auth0'} if row else None
