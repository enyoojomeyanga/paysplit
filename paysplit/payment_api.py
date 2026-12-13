"""Optional payment endpoints. Never registered without a configured adapter."""
from typing import Annotated
from fastapi import Depends, Request, Path
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from .domain import MAX_MINOR
from .sandbox_payments import PaymentError
from .webhooks import WebhookError, MAX_BODY

Id=Annotated[str,Field(pattern=r'^[A-Za-z0-9_-]{1,100}$')]
PathId=Annotated[str,Path(pattern=r'^[A-Za-z0-9_-]{1,100}$')]
class Payin(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    user_id:Id
    idempotency_key:Id
    amount_minor:Annotated[int,Field(ge=1,le=MAX_MINOR,strict=True)]

def register_payments(app,auth,bearer,payments):
    payments.migrate()
    @app.exception_handler(PaymentError)
    async def payment_error(request:Request,exc:PaymentError):
        return JSONResponse(status_code=exc.status,content={'error':{'code':str(exc)}})
    @app.exception_handler(WebhookError)
    async def webhook_error(request:Request,exc:WebhookError):
        return JSONResponse(status_code=exc.status,content={'error':{'code':exc.code}})
    def administrator(credentials:Annotated[HTTPAuthorizationCredentials|None,Depends(bearer)]):
        return auth.resolve(credentials.credentials if credentials else '','admin')['id']
    Admin=Annotated[str,Depends(administrator)]

    @app.post('/v1/admin/sandbox-payins',status_code=202)
    def initiate(body:Payin,admin:Admin):
        return payments.initiate(admin,body.user_id,body.idempotency_key,body.amount_minor)

    @app.get('/v1/admin/sandbox-payins/{key}')
    def get(key:PathId,admin:Admin):
        return payments.get(admin,key)

    @app.post('/v1/provider/webhooks')
    async def webhook(request:Request):
        body=bytearray()
        async for chunk in request.stream():
            if len(body)+len(chunk)>MAX_BODY:
                raise WebhookError(413,'PAYLOAD_TOO_LARGE')
            body.extend(chunk)
        return await run_in_threadpool(payments.receive,bytes(body),tuple(request.headers.multi_items()))
