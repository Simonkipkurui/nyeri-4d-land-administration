"""Strict Auth0 tenant configuration and post-validation identity policy."""
from dataclasses import dataclass,field
import hashlib,math,re,time
from app.config import env_text

class IdentityDenied(ValueError):
    def __init__(self,reason='authentication_failed'):
        self.reason=reason;super().__init__('Managed authentication was not accepted')

@dataclass(frozen=True)
class Auth0Config:
    enabled: bool=False
    domain: str=''
    client_id: str=''
    client_secret: str=field(default='',repr=False)

    @classmethod
    def from_env(cls):
        enabled=env_text('AUTH0_ENABLED','false').lower()
        if enabled not in {'true','false'}:raise ValueError('AUTH0_ENABLED must be true or false; value suppressed')
        if enabled=='false':return cls()
        return cls(True,env_text('AUTH0_DOMAIN'),env_text('AUTH0_CLIENT_ID'),env_text('AUTH0_CLIENT_SECRET')).validate()

    def validate(self):
        if not self.enabled:return self
        labels=self.domain.split('.')
        valid_domain=(len(self.domain)<=253 and len(labels)>=3 and self.domain.endswith('.auth0.com')
                      and all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',p) for p in labels))
        if not valid_domain or not re.fullmatch(r'[A-Za-z0-9_-]{12,128}',self.client_id):
            raise ValueError('Auth0 requires a tenant hostname and complete client ID; values suppressed')
        if not 24<=len(self.client_secret)<=4096 or any(ord(c)<33 for c in self.client_secret):
            raise ValueError('Auth0 requires a complete private client secret; value suppressed')
        return self

    @property
    def issuer(self):return 'https://'+self.domain+'/'
    @property
    def discovery_url(self):return self.issuer+'.well-known/openid-configuration'


def canonical_username(issuer,subject):
    return 'oidc_'+hashlib.sha256((issuer+'\n'+subject).encode('utf-8')).hexdigest()[:48]


def identity_policy(claims,config,expected_nonce,now=None):
    """Claims MUST already be signature/issuer/audience validated by Authlib."""
    now=time.time() if now is None else now
    if claims.get('iss')!=config.issuer:raise IdentityDenied()
    aud=claims.get('aud');audiences=[aud] if isinstance(aud,str) else aud
    if not isinstance(audiences,list) or config.client_id not in audiences:raise IdentityDenied()
    if len(audiences)>1 and claims.get('azp')!=config.client_id:raise IdentityDenied()
    if claims.get('nonce')!=expected_nonce or not isinstance(expected_nonce,str) or not expected_nonce:raise IdentityDenied()
    for name in ('exp','iat'):
        value=claims.get(name)
        if type(value) not in (int,float) or not math.isfinite(value):raise IdentityDenied()
    if claims['exp']<=now or claims['iat']>now+30:raise IdentityDenied()
    if 'nbf' in claims and (type(claims['nbf']) not in (int,float) or not math.isfinite(claims['nbf']) or claims['nbf']>now+30):raise IdentityDenied()
    subject=claims.get('sub')
    if not isinstance(subject,str) or not subject.strip() or len(subject)>512 or any(ord(c)<32 for c in subject):raise IdentityDenied()
    if claims.get('email_verified') is not True:raise IdentityDenied('email_verification_required')
    email=claims.get('email')
    if not isinstance(email,str) or not 3<=len(email)<=320 or '@' not in email or any(ord(c)<33 for c in email):raise IdentityDenied('email_verification_required')
    display=claims.get('name') or claims.get('nickname') or 'Portal viewer'
    if not isinstance(display,str):display='Portal viewer'
    display=''.join(c for c in display if ord(c)>=32).strip()[:80] or 'Portal viewer'
    return {'issuer':config.issuer,'subject':subject,'username':canonical_username(config.issuer,subject),'email':email,'display_name':display,'expires_at':claims['exp']}
