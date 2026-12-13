"""Credential-gated sandbox operations; no provider payment injection."""
from typing import Annotated
from fastapi import Depends, HTTPException, Query, Path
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
