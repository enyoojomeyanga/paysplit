"""Authenticated onboarding routes; no client-controlled KYC result."""
from typing import Annotated,Literal
from fastapi import Depends,HTTPException
from pydantic import BaseModel,ConfigDict,Field
from .dojah import KYCProviderError
from .hepaid_http import HePaidError

class Profile(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    country:Literal['NG']
    phone:Annotated[str,Field(min_length=11,max_length=14)]

class DirectStart(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    method:Literal['BVN','NIN']
    number:Annotated[str,Field(pattern=r'^[0-9]{11}$')]

class Start(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    method:Literal['BVN','NIN']

def register_onboarding(app,onboarding,principal,provisioning=None):
    onboarding.migrate()
    User=Annotated[str,Depends(principal)]
    @app.get('/v1/onboarding')
    def status(user:User):
        return onboarding.status(user)
    @app.put('/v1/onboarding/profile')
    def profile(body:Profile,user:User):
        return onboarding.profile(user,body.country,body.phone)
    @app.post('/v1/onboarding/verification')
    def start(body:Start,user:User):
        try: return onboarding.start(user,body.method)
        except KYCProviderError: raise HTTPException(503,'VERIFICATION_PROVIDER_UNAVAILABLE') from None
    @app.post('/v1/onboarding/refresh')
    def refresh(user:User):
        try: return onboarding.refresh(user)
        except KYCProviderError: raise HTTPException(503,'VERIFICATION_PROVIDER_UNAVAILABLE') from None
    if provisioning is not None:
        @app.post('/v1/onboarding/direct-verification')
        def direct(body:DirectStart,user:User):
            try: return provisioning.verify_direct(user,body.method,body.number)
            except KYCProviderError:
                raise HTTPException(503,'VERIFICATION_PROVIDER_UNAVAILABLE') from None
            except HePaidError:
                raise HTTPException(503,'FUNDING_PROVIDER_UNAVAILABLE') from None
        @app.get('/v1/onboarding/salary-account')
        def salary_account(user:User):
            # Read only; never creates an account in response to a GET.
            with onboarding.store.connect() as c:
                onboarding.store._eligible(c,user)
                bound=provisioning.ledger._binding(c,user)
            try: return provisioning._details(user,bound)
            except HePaidError:
                raise HTTPException(503,'FUNDING_PROVIDER_UNAVAILABLE') from None
        @app.post('/v1/onboarding/salary-account')
        def provision(user:User):
            try: return provisioning.provision(user)
            except (KYCProviderError,HePaidError):
                raise HTTPException(503,'FUNDING_PROVIDER_UNAVAILABLE') from None
