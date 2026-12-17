"""Credential-gated sandbox operations; no provider payment injection."""
from typing import Annotated
from fastapi import Depends, HTTPException, Query, Path, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel,ConfigDict,Field
from .admin_payins import AdminPayins
from .notification_delivery import DDL
from .hepaid_http import HePaidError
from .administration import audit

Id=Annotated[str,Field(pattern=r'^[A-Za-z0-9_-]{1,100}$')]
PathId=Annotated[str,Path(pattern=r'^[A-Za-z0-9_-]{1,100}$')]
Limit=Annotated[int,Query(ge=1,le=100)]
Offset=Annotated[int,Query(ge=0,le=100000)]

class Payin(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    user_id:Id
    request_id:Id
    amount_minor:Annotated[int,Field(strict=True,ge=100,le=10_000_000_000)]

class Evidence(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    provider_reference:Id

class PasswordChange(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    current_password:Annotated[str,Field(min_length=1,max_length=128)]
    new_password:Annotated[str,Field(min_length=15,max_length=128)]
    confirm_password:Annotated[str,Field(min_length=15,max_length=128)]

class AdminProfile(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    current_password:Annotated[str,Field(min_length=1,max_length=128)]
    first_name:Annotated[str,Field(min_length=1,max_length=80)]
    last_name:Annotated[str,Field(min_length=1,max_length=80)]
    phone:Annotated[str,Field(min_length=11,max_length=14)]

def register_operations(app,ledger,auth,bearer,provisioning):
    store=ledger.store
    with store.tx() as c: c.execute(DDL)
    def administrator(credentials:Annotated[HTTPAuthorizationCredentials|None,Depends(bearer)]):
        return auth.resolve(credentials.credentials if credentials else '','admin')['id']
    Admin=Annotated[str,Depends(administrator)]
    @app.get('/v1/admin/wallet-ledger/mail-queue')
    def mail_queue(admin:Admin,limit:Limit=50,offset:Offset=0):
        with store.tx() as c:
            store._one(c,'SELECT id FROM administrators WHERE id=? AND active=1',(admin,))
            audit(c,'admin',admin,'hp_mail_queue_viewed','platform')
            return [dict(r) for r in c.execute("""SELECT user_id,event,reference,state,sent_at,reason
                FROM hp_mail_queue ORDER BY user_id,event,reference LIMIT ? OFFSET ?""",(limit,offset))]
    from .settings import Settings
    settings=Settings(auth); settings.migrate()
    Credential=Annotated[HTTPAuthorizationCredentials|None,Depends(bearer)]
    def identity(credentials):
        return auth.resolve(credentials.credentials if credentials else '')
    def peer(request):
        return request.client.host if request.client else 'unknown'
    @app.put('/v1/settings/password')
    def change_password(body:PasswordChange,request:Request,credentials:Credential):
        return settings.change_password(identity(credentials),body.current_password,body.new_password,body.confirm_password,peer(request))
    @app.get('/v1/admin/profile')
    def profile(credentials:Credential):
        return settings.admin_profile(identity(credentials))
    @app.put('/v1/admin/profile')
    def edit_profile(body:AdminProfile,request:Request,credentials:Credential):
        return settings.edit_admin(identity(credentials),body.current_password,body.first_name,body.last_name,body.phone,peer(request))
    if ledger.reconciliation:
        from .hepaid_reconciliation import request_sync
        @app.get('/v1/admin/wallet-ledger/reconciliation')
        def reconciliation_status(admin:Admin,limit:Limit=50,offset:Offset=0):
            with store.tx() as c:
                store._one(c,'SELECT id FROM administrators WHERE id=? AND active=1',(admin,))
                audit(c,'admin',admin,'hp_reconciliation_viewed','platform')
                worker=dict(store._one(c,'SELECT last_started,last_finished,last_result FROM hp_poll_control WHERE id=1'))
                wallets=[dict(r) for r in c.execute('''SELECT user_id,state,next_page,last_attempt,last_success,reason,due_at
                    FROM hp_poll_checkpoint ORDER BY user_id LIMIT ? OFFSET ?''',(limit,offset))]
                return {'worker':worker,'wallets':wallets}
        @app.post('/v1/admin/wallet-ledger/reconciliation/{user_id}',status_code=202)
        def queue_sync(user_id:PathId,admin:Admin):
            return request_sync(store,admin,user_id)
    if provisioning is None: return
    payins=AdminPayins(ledger,provisioning.hepaid)
    payins.migrate()
    @app.post('/v1/admin/wallet-ledger/payins',status_code=202)
    def prepare(body:Payin,admin:Admin):
        try: return payins.prepare(admin,body.user_id,body.request_id,body.amount_minor)
        except HePaidError: raise HTTPException(503,'FUNDING_PROVIDER_UNAVAILABLE') from None
    @app.get('/v1/admin/wallet-ledger/payins')
    def history(admin:Admin,limit:Limit=50,offset:Offset=0):
        return payins.list(admin,limit,offset)
    @app.put('/v1/admin/wallet-ledger/payins/{request_id}/receipt')
    def link(request_id:PathId,body:Evidence,admin:Admin):
        return payins.link_receipt(admin,request_id,body.provider_reference)
