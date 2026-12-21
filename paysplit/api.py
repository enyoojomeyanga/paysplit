"""Local-only HTTP boundary. Static dev tokens are NOT assessment authentication."""
import json
import os
import secrets
import sqlite3
from typing import Annotated, Literal
from uuid import uuid4
from fastapi import Depends, FastAPI, HTTPException, Path, Request, Query
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .domain import DomainError, MAX_MINOR
from .store import Store

Identifier = Annotated[str, Path(pattern=r'^[A-Za-z0-9_-]{1,100}$')]
Amount = Annotated[int, Field(strict=True, ge=1, le=MAX_MINOR)]
class Body(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
class DestinationInput(Body):
    kind: Literal['wallet','beneficiary']
class RuleInput(Body):
    method: Literal['fixed','percentage']
    value: Amount
    priority: Annotated[int, Field(strict=True, ge=1, le=10)]
    active: bool = False
    @model_validator(mode='after')
    def check_percentage(self):
        if self.method=='percentage' and self.value>10000:
            raise ValueError('percentage must be 1–10000 basis points')
        return self
class RunInput(Body):
    receipt_id: Annotated[str, Field(pattern=r'^[A-Za-z0-9_-]{1,100}$')]
    revision: Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]
class DestinationOut(BaseModel):
    id: str
    kind: Literal['wallet','beneficiary']
class RuleOut(BaseModel):
    id: str
    destination_id: str
    method: Literal['fixed','percentage']
    value: int
    priority: int
    active: bool
class ReceiptOut(BaseModel):
    id: str
    cycle: str
    amount_minor: int
class BalanceOut(BaseModel):
    currency: Literal['NGN'] = 'NGN'
    eligible: bool
    balances_minor: dict[str,int]
class RunSummary(BaseModel):
    id: str
    receipt_id: str
    cycle: str
    trigger: str
    status: str
class AllocationOut(BaseModel):
    id: str
    rule_id: str
    destination_id: str
    kind: str
    method: str
    priority: int
    requested_minor: int
    available_before_minor: int | None
    status: str
class RunOut(RunSummary):
    allocations: list[AllocationOut]
    balances_minor: dict[str,int]
class PreviewRow(BaseModel):
    rule_id: str
    requested_minor: int
    available_before_minor: int
    allocated_minor: int
    status: str
class PreviewOut(BaseModel):
    receipt_id: str
    cycle: str
    salary_minor: int
    available_minor: int
    remaining_minor: int
    rows: list[PreviewRow]
    revision: str

bearer = HTTPBearer(auto_error=False)

def create_app(store: Store, tokens: dict[str,str] | None = None, *, webhook=None, admin_tokens=None, auth=None, payments=None, hepaid_inbox=None, wallet_ledger=None, onboarding=None, provisioning=None) -> FastAPI:
    if onboarding is not None and (auth is None or onboarding.store is not store or payments is not None):
        raise ValueError('KYC requires isolated credential mode')
    if provisioning is not None and (onboarding is None or wallet_ledger is None or provisioning.kyc is not onboarding or provisioning.ledger is not wallet_ledger):
        raise ValueError('Provisioning requires matching KYC and wallet ledger')
    if wallet_ledger is not None:
        if (auth is None or wallet_ledger.store is not store or payments is not None
                or (hepaid_inbox is None)!=wallet_ledger.reconciliation):
            raise ValueError('Wallet ledger requires isolated credential and exactly one synchronization mode')
        with store.connect() as c:
            if c.execute('SELECT 1 FROM salary_receipts LIMIT 1').fetchone() or c.execute('SELECT 1 FROM collection_bindings LIMIT 1').fetchone():
                raise ValueError('Dedicated wallet-mode database required')
    if hepaid_inbox is not None and (auth is None or hepaid_inbox.store is not store or payments is not None):
        raise ValueError('HePaid intake requires isolated credential mode and the same store')
    if payments is not None and (auth is None or payments.store is not store):
        raise ValueError('Sandbox payments require verified credential mode and the same store')
    tokens = tokens or {}
    if auth is not None and (tokens or admin_tokens or webhook is not None or auth.store is not store):
        raise ValueError('Real authentication cannot coexist with fixture credentials or webhooks')
    if auth is not None:
        auth.migrate()
    if (auth is None and not tokens) or any(not isinstance(t,str) or len(t)<32 or not t.isascii() or any(ch.isspace() for ch in t) or not isinstance(u,str) for t,u in tokens.items()):
        raise ValueError('Local token mapping required; tokens must be at least 32 ASCII characters')
    tokens=dict(tokens)
    app=FastAPI(title='PaySplit sandbox API' if auth else 'PaySplit local development API',version='0.6.0' if auth else '0.5.0',description='Real credential mode; financial provider integrations pending.' if auth else 'LOCAL ONLY. Static development credentials; optional synthetic webhook contract; no real KYC or payments.')
    @app.middleware('http')
    async def no_sensitive_cache(request: Request, call_next):
        response=await call_next(request)
        if request.url.path.startswith('/v1/'):
            response.headers['Cache-Control']='no-store'
        return response
    def principal(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> str:
        token=credentials.credentials if credentials else ''
        if auth is not None:
            return auth.resolve(token,'customer')['id']
        if token.isascii():
            for expected,user in tokens.items():
                if secrets.compare_digest(token,expected):
                    with store.connect() as c:
                        if c.execute('SELECT 1 FROM users WHERE id=?',(user,)).fetchone(): return user
        raise HTTPException(401,detail='UNAUTHENTICATED',headers={'WWW-Authenticate':'Bearer'})
    User=Annotated[str, Depends(principal)]
    @app.exception_handler(DomainError)
    async def domain_error(request: Request, exc: DomainError):
        code=str(exc)
        status=404 if code=='NOT_FOUND' else 403 if code=='FINANCIAL_ACTION_BLOCKED' else 409 if code in {'DESTINATION_ALREADY_HAS_RULE','CYCLE_ALREADY_CLAIMED','NO_ACTIVE_RULES','PREVIEW_STALE'} else 422
        return JSONResponse(status_code=status,content={'error':{'code':code}})
    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Never reflect raw input or exception contexts.
        return JSONResponse(status_code=422,content={'error':{'code':'INVALID_REQUEST','fields':[{'path':list(e['loc']),'type':e['type']} for e in exc.errors()]}})
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return JSONResponse(status_code=exc.status_code,content={'error':{'code':exc.detail if isinstance(exc.detail,str) else 'HTTP_ERROR'}},headers=exc.headers)
    @app.exception_handler(sqlite3.IntegrityError)
    async def constraint_error(request: Request, exc: sqlite3.IntegrityError):
        return JSONResponse(status_code=409,content={'error':{'code':'CONSTRAINT_CONFLICT'}})
    @app.exception_handler(sqlite3.OperationalError)
    async def database_error(request: Request, exc: sqlite3.OperationalError):
        return JSONResponse(status_code=503,content={'error':{'code':'DATABASE_UNAVAILABLE'}})
    if auth is not None:
        from .security import BoundedJSON
        app.add_middleware(BoundedJSON)
    @app.get('/health')
    def health():
        with store.connect() as c: c.execute('SELECT 1').fetchone()
        return {'status':'ok','environment':'wallet-sandbox' if wallet_ledger is not None else 'local-development',**({'sync_mode':'reconciliation' if wallet_ledger.reconciliation else 'webhook'} if wallet_ledger is not None else {})}
    @app.get('/v1/me/balances',response_model=BalanceOut)
    def balances(user: User):
        with store.connect() as c:
            c.execute('BEGIN')
            u=store._one(c,'SELECT eligible FROM users WHERE id=?',(user,))
            return {'eligible':bool(u['eligible']),'balances_minor':{r['id']:store._balance(c,r['id']) for r in c.execute('SELECT id FROM accounts WHERE user_id=?',(user,))}}
    @app.get('/v1/destinations',response_model=list[DestinationOut])
    def destinations(user: User,limit: Annotated[int,Query(ge=1,le=100)]=50,offset: Annotated[int,Query(ge=0,le=100000)]=0):
        with store.connect() as c:
            if wallet_ledger is not None:
                return [dict(r) for r in c.execute("""SELECT d.id,d.kind FROM destinations d
                    LEFT JOIN hp_destination_details m ON m.destination_id=d.id
                    WHERE d.user_id=? AND COALESCE(m.archived,0)=0 ORDER BY d.id LIMIT ? OFFSET ?""",(user,limit,offset))]
            return [dict(r) for r in c.execute('SELECT id,kind FROM destinations WHERE user_id=? ORDER BY id LIMIT ? OFFSET ?',(user,limit,offset))]
    @app.post('/v1/destinations',status_code=201,response_model=DestinationOut)
    def add_destination(body: DestinationInput,user: User):
        dest=str(uuid4()); store.add_destination(user,dest,body.kind)
        return {'id':dest,'kind':body.kind}
    @app.get('/v1/rules',response_model=list[RuleOut])
    def rules(user: User,limit: Annotated[int,Query(ge=1,le=100)]=50,offset: Annotated[int,Query(ge=0,le=100000)]=0):
        with store.connect() as c:
            if wallet_ledger is not None:
                return [dict(r) for r in c.execute("""SELECT r.* FROM rules r JOIN destinations d ON d.id=r.destination_id
                    LEFT JOIN hp_destination_details m ON m.destination_id=d.id
                    WHERE d.user_id=? AND COALESCE(m.archived,0)=0 ORDER BY priority,seq LIMIT ? OFFSET ?""",(user,limit,offset))]
            return [dict(r) for r in c.execute('SELECT r.* FROM rules r JOIN destinations d ON d.id=r.destination_id WHERE d.user_id=? ORDER BY priority,seq LIMIT ? OFFSET ?',(user,limit,offset))]
    @app.put('/v1/destinations/{destination_id}/rule',response_model=RuleOut)
    def save_rule(destination_id: Identifier,body: RuleInput,user: User):
        with store.connect() as c:
            store._one(c,'SELECT id FROM destinations WHERE id=? AND user_id=?',(destination_id,user))
            existing=c.execute('SELECT id FROM rules WHERE destination_id=?',(destination_id,)).fetchone()
        rule_id=existing['id'] if existing else 'rule-'+str(uuid4())
        store.save_rule(user,rule_id,destination_id,body.method,body.value,body.priority,body.active)
        return {'id':rule_id,'destination_id':destination_id,**body.model_dump()}
    @app.get('/v1/salary-receipts',response_model=list[ReceiptOut])
    def receipts(user: User,limit: Annotated[int,Query(ge=1,le=100)]=50,offset: Annotated[int,Query(ge=0,le=100000)]=0):
        with store.connect() as c:
            return [dict(r) for r in c.execute('SELECT id,cycle,amount AS amount_minor FROM salary_receipts WHERE user_id=? ORDER BY cycle DESC,id LIMIT ? OFFSET ?',(user,limit,offset))]
    @app.get('/v1/salary-receipts/{receipt_id}/preview',response_model=PreviewOut)
    def preview_run(receipt_id: Identifier,user: User):
        return store.preview_run(user,receipt_id)
    @app.post('/v1/runs',response_model=RunOut)
    def start_run(body: RunInput,user: User):
        run_id=store.start_run(user,body.receipt_id,'manual',expected_revision=body.revision)
        return run_report(user,run_id)
    def run_report(user,run_id):
        report=store.report(user,run_id)
        return {**report,'balances_minor':report['balances'],'allocations':[{**r,'requested_minor':r['requested'],'available_before_minor':r['available_before']} for r in report['allocations']]}
    @app.get('/v1/runs/{run_id}',response_model=RunOut)
    def get_run(run_id: Identifier,user: User):
        return run_report(user,run_id)
    @app.get('/v1/runs',response_model=list[RunSummary])
    def runs(user: User,limit: Annotated[int,Query(ge=1,le=100)]=50,offset: Annotated[int,Query(ge=0,le=100000)]=0):
        with store.connect() as c:
            return [dict(r) for r in c.execute('SELECT * FROM runs WHERE user_id=? ORDER BY cycle DESC,id LIMIT ? OFFSET ?',(user,limit,offset))]
    if webhook is not None:
        from .webhooks import LocalWebhook, WebhookError, MAX_BODY
        from starlette.concurrency import run_in_threadpool
        if not isinstance(webhook, LocalWebhook) or webhook.store is not store:
            raise ValueError('Expected local webhook bound to this store')
        @app.post('/v1/local/webhooks', include_in_schema=True)
        async def local_webhook(request: Request):
            if len(request.headers.getlist('x-local-timestamp'))!=1 or len(request.headers.getlist('x-local-signature'))!=1:
                return JSONResponse(status_code=401,content={'error':{'code':'SIGNATURE_INVALID'}})
            body=bytearray()
            async for chunk in request.stream():
                if len(body)+len(chunk)>MAX_BODY:
                    return JSONResponse(status_code=413,content={'error':{'code':'PAYLOAD_TOO_LARGE'}})
                body.extend(chunk)
            try:
                return await run_in_threadpool(webhook.ingest,bytes(body),request.headers.get('x-local-timestamp',''),request.headers.get('x-local-signature',''))
            except WebhookError as exc:
                return JSONResponse(status_code=exc.status,content={'error':{'code':exc.code}})
    from .reporting_api import register_reporting
    register_reporting(app,store,principal,bearer,tokens,admin_tokens or {},auth=auth)
    if auth is not None:
        from .auth_api import register_auth
        register_auth(app,auth,bearer)
    if payments is not None:
        from .payment_api import register_payments
        register_payments(app,auth,bearer,payments)
    if hepaid_inbox is not None:
        from .hepaid_webhooks import MAX_BODY as HEPAID_MAX_BODY
        from .webhooks import WebhookError
        from starlette.concurrency import run_in_threadpool
        hepaid_inbox.migrate()
        @app.post('/v1/hepaid/webhooks')
        async def hepaid_webhook(request: Request):
            body=bytearray()
            async for chunk in request.stream():
                if len(body)+len(chunk)>HEPAID_MAX_BODY:
                    return JSONResponse(status_code=413,content={'error':{'code':'PAYLOAD_TOO_LARGE'}})
                body.extend(chunk)
            try:
                return await run_in_threadpool(hepaid_inbox.receive,bytes(body),tuple(request.headers.items()))
            except WebhookError as exc:
                return JSONResponse(status_code=exc.status,content={'error':{'code':exc.code}})
    if wallet_ledger is not None:
        if wallet_ledger.reconciliation:
            from .hepaid_reconciliation import Reconciliation
            # Initialize the additive poll schema without provider requests.
            # Use the same trusted product configuration as provisioning.
            if provisioning is None: raise ValueError('Reconciliation requires trusted provisioning')
            wallet_ledger.migrate()
            Reconciliation(wallet_ledger,provisioning.hepaid,product_id=provisioning.product_id,
                           organization_id=provisioning.organization_id).migrate()
        # Do not advertise legacy financial projections that omit wallet-mode activity.
        legacy_paths={
            '/v1/salary-receipts','/v1/salary-receipts/{receipt_id}/preview',
            '/v1/runs','/v1/runs/{run_id}','/v1/me/summary','/v1/transactions',
            '/v1/transactions/{kind}/{reference}','/v1/transactions/{kind}/{reference}/receipt.pdf',
            '/v1/me/export','/v1/admin/overview','/v1/admin/users',
            '/v1/admin/users/{user_id}','/v1/admin/users/{user_id}/transactions',
            '/v1/admin/salary-receipts','/v1/admin/dead-letters','/v1/admin/runs/{run_id}',
        }
        app.router.routes[:]=[r for r in app.router.routes if getattr(r,'path',None) not in legacy_paths]
        from .hepaid_api import register_wallet_api
        register_wallet_api(app,wallet_ledger,auth,principal,bearer)
    if onboarding is not None:
        from .onboarding_api import register_onboarding
        register_onboarding(app,onboarding,principal,provisioning)
    if auth is not None and wallet_ledger is not None:
        from .operations_api import register_operations
        register_operations(app,wallet_ledger,auth,bearer,provisioning)
        from .web import register_web
        register_web(app)
    return app

def app_from_env():
    """Uvicorn factory; fails closed unless explicitly enabled for local development."""
    if os.environ.get('PAYSPLIT_AUTH_MODE')=='smtp':
        from .auth import Auth, allowed_emails_from_env
        from .mailer import SMTPMailer
        from .postgres import PostgresStore
        if os.environ.get('PAYSPLIT_LOCAL_ONLY')=='1' or os.environ.get('PAYSPLIT_DEV_TOKENS'):
            raise RuntimeError('Fixture configuration prohibited in credential mode')
        from .hepaid_sync import sync_mode
        if os.environ.get('PAYSPLIT_WALLET_SANDBOX')=='1' and sync_mode()=='reconciliation':
            from .preflight import database_config
            store=database_config()
        else:
            store=PostgresStore(os.environ['DATABASE_URL'],os.environ.get('PAYSPLIT_DB_SCHEMA','paysplit'))
        if store.health()!=1:
            raise RuntimeError('Run PostgreSQL migration before starting')
        auth=Auth(store,SMTPMailer.from_env(),allowed_emails=allowed_emails_from_env())
        if os.environ.get('PAYSPLIT_WALLET_SANDBOX')=='1':
            from .hepaid_webhooks import HePaidInbox,HePaidSignature
            from .hepaid_http import HePaidHTTP
            from .hepaid_ledger import WalletLedger
            from .dojah import DojahSandbox
            from .onboarding import Onboarding
            from .provisioning import Provisioning
            from .sandbox import check_configuration
            from .hepaid_sync import sync_mode
            check_configuration()
            reconcile=sync_mode()=='reconciliation'
            ledger=WalletLedger(store,reconciliation=reconcile)
            inbox=None if reconcile else HePaidInbox(store,HePaidSignature(os.environ['HEPAID_WEBHOOK_SECRET']))
            from .direct_kyc import DirectSandbox
            dojah=DojahSandbox.from_env()
            onboarding=Onboarding(store,dojah,direct=DirectSandbox.from_env(dojah))
            provisioning=Provisioning(onboarding,ledger,HePaidHTTP.from_env(),
                product_id=os.environ['HEPAID_PRODUCT_ID'],organization_id=os.environ['HEPAID_ORGANIZATION_ID'])
            return create_app(store,auth=auth,wallet_ledger=ledger,hepaid_inbox=inbox,onboarding=onboarding,provisioning=provisioning)
        return create_app(store,auth=auth)
    if os.environ.get('PAYSPLIT_LOCAL_ONLY')!='1':
        raise RuntimeError('Local development flag required; do not deploy this API publicly')
    return create_app(Store(os.environ['PAYSPLIT_DB']),json.loads(os.environ['PAYSPLIT_DEV_TOKENS']))
