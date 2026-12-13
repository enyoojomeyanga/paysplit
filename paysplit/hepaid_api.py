"""Customer and admin API for the segregated ledger; explicit sandbox injection."""
from typing import Annotated
from fastapi import Depends, HTTPException, Path, Query
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field
from .domain import MAX_MINOR
from .administration import audit

Id=Annotated[str,Field(pattern=r'^[A-Za-z0-9_-]{1,100}$')]
PathId=Annotated[str,Path(pattern=r'^[A-Za-z0-9_-]{1,100}$')]
Cap=Annotated[int,Field(strict=True,ge=0,le=MAX_MINOR)]
Limit=Annotated[int,Query(ge=1,le=100)]
Offset=Annotated[int,Query(ge=0,le=100000)]
class Preview(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    receipt_id:Id
    fee_caps:dict[Id,Cap]=Field(default_factory=dict,max_length=100)

class Consent(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    bank_code:Annotated[str,Field(pattern=r'^[0-9]{3,6}$')]
    account_number:Annotated[str,Field(pattern=r'^[0-9]{10}$')]
    account_name:Annotated[str,Field(min_length=1,max_length=200)]

class AutoPolicy(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    fee_caps:dict[Id,Cap]=Field(default_factory=dict,max_length=100)

class Run(Preview):
    revision:Annotated[str,Field(pattern=r'^[a-f0-9]{64}$')]

def summary(c,ledger,user):
    store=ledger.store
    eligible=bool(store._one(c,'SELECT eligible FROM users WHERE id=?',(user,))['eligible'])
    bound=c.execute('SELECT 1 FROM hp_wallet_binding WHERE user_id=?',(user,)).fetchone() is not None
    received=c.execute('SELECT COALESCE(SUM(gross),0) AS gross,COALESCE(SUM(net),0) AS net,COALESCE(SUM(fee-organization_fee),0) AS fees FROM hp_credit WHERE user_id=?',(user,)).fetchone()
    totals=c.execute("""SELECT COALESCE(SUM(CASE WHEN a.kind='wallet' AND a.status='successful' THEN a.requested ELSE 0 END),0) AS goals,
        COALESCE(SUM(CASE WHEN a.kind='beneficiary' AND a.status='successful' THEN a.requested ELSE 0 END),0) AS paid,
        COALESCE(SUM(CASE WHEN a.status IN ('successful','reversed') THEN i.actual_fee ELSE 0 END),0) AS payout_fees,
        COALESCE(SUM(CASE WHEN a.status='reversed' THEN a.requested ELSE 0 END),0) AS reversed
        FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id LEFT JOIN hp_intent i ON i.allocation_id=a.id WHERE r.user_id=?""",(user,)).fetchone()
    balances={'salary':0,'reserved':0,'wallet':0}
    for a in c.execute('SELECT id,kind FROM accounts WHERE user_id=?',(user,)):
        balances[a['kind']]+=store._balance(c,a['id'])
    return {'currency':'NGN','eligible':eligible,'funding_account_bound':bound,'period':'all_history',
            'gross_received_minor':received['gross'],'net_received_minor':received['net'],
            'incoming_fees_minor':received['fees'],'payout_fees_minor':totals['payout_fees'],
            'beneficiary_settled_minor':totals['paid'],'reversed_principal_minor':totals['reversed'],
            'wallet_allocated_minor':totals['goals'],'salary_available_minor':balances['salary'],
            'reserved_minor':balances['reserved'],'wallet_balance_minor':balances['wallet']}

def register_wallet_api(app,ledger,auth,principal,bearer):
    store=ledger.store
    from .hepaid_authorizations import Authorizations
    from .hepaid_outbound import Outbound
    authorizations=Authorizations(ledger)
    Outbound(ledger).migrate()
    from .hepaid_worker import SCHEMA
    with store.tx() as c: c.execute(SCHEMA)
    User=Annotated[str,Depends(principal)]
    def administrator(credentials:Annotated[HTTPAuthorizationCredentials|None,Depends(bearer)]):
        return auth.resolve(credentials.credentials if credentials else '','admin')['id']
    Admin=Annotated[str,Depends(administrator)]
    def check_admin(c,admin,action,target):
        if not c.execute('SELECT 1 FROM administrators WHERE id=? AND active=1',(admin,)).fetchone():
            raise HTTPException(403,'ADMIN_REQUIRED')
        audit(c,'admin',admin,action,target)
    @app.get('/v1/wallet-ledger/summary')
    def my_summary(user:User):
        with store.connect() as c:
            c.execute('BEGIN'); return summary(c,ledger,user)
    @app.get('/v1/wallet-ledger/receipts')
    def receipts(user:User,limit:Limit=50,offset:Offset=0):
        with store.connect() as c:
            return [dict(x) for x in c.execute("""SELECT id,cycle,gross AS gross_minor,net AS net_minor,fee AS fee_minor,
                organization_fee AS organization_fee_minor,paid_at FROM hp_credit WHERE user_id=?
                ORDER BY paid_at DESC,id LIMIT ? OFFSET ?""",(user,limit,offset))]
    @app.post('/v1/wallet-ledger/preview')
    def preview(body:Preview,user:User):
        return ledger.preview(user,body.receipt_id,body.fee_caps)
    @app.post('/v1/wallet-ledger/runs',status_code=201)
    def start(body:Run,user:User):
        run=authorizations.manual_start(user,body.receipt_id,body.fee_caps,body.revision)
        return ledger.report(user,run)
    @app.get('/v1/wallet-ledger/runs')
    def runs(user:User,limit:Limit=50,offset:Offset=0):
        with store.connect() as c:
            return [dict(x) for x in c.execute('SELECT id,receipt_id,cycle FROM hp_run WHERE user_id=? ORDER BY cycle DESC,id LIMIT ? OFFSET ?',(user,limit,offset))]
    @app.get('/v1/wallet-ledger/runs/{run_id}')
    def run(run_id:PathId,user:User):
        return ledger.report(user,run_id)
    @app.get('/v1/wallet-ledger/transactions')
    def transactions(user:User,limit:Limit=50,offset:Offset=0):
        # Current transaction state; immutable journal statement remains separate.
        with store.connect() as c:
            return [dict(x) for x in c.execute("""SELECT 'salary' AS kind,id AS reference,cycle,gross AS requested_minor,
                 net AS actual_minor,fee-organization_fee AS charged_fee_minor,'successful' AS status
                 FROM hp_credit WHERE user_id=?
                 UNION ALL
                 SELECT a.kind,a.id,r.cycle,a.requested,
                   CASE WHEN a.status='successful' THEN a.requested ELSE 0 END,
                   CASE WHEN a.status IN ('successful','reversed') THEN COALESCE(i.actual_fee,0) ELSE 0 END,a.status
                 FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id LEFT JOIN hp_intent i ON i.allocation_id=a.id
                 WHERE r.user_id=? ORDER BY cycle DESC,kind,reference LIMIT ? OFFSET ?""",(user,user,limit,offset))]
    @app.get('/v1/admin/wallet-ledger/events')
    def events(admin:Admin,limit:Limit=50,offset:Offset=0):
        with store.tx() as c:
            check_admin(c,admin,'hp_event_queue_viewed','platform')
            return [dict(x) for x in c.execute("""SELECT i.event_id,i.event_type,i.received_at,
                COALESCE(w.state,'unclaimed') AS state,w.attempts,w.reason
                FROM hepaid_inbox i LEFT JOIN hp_event_work w ON w.event_id=i.event_id
                WHERE i.state='pending_review' ORDER BY i.received_at DESC,i.event_id LIMIT ? OFFSET ?""",(limit,offset))]
    @app.get('/v1/admin/wallet-ledger/reservations')
    def reservations(admin:Admin,limit:Limit=50,offset:Offset=0):
        with store.tx() as c:
            check_admin(c,admin,'hp_reservations_viewed','platform')
            return [dict(x) for x in c.execute("""SELECT a.id,r.user_id,a.destination_id,a.requested,a.fee_cap,
                CASE WHEN i.allocation_id IS NULL THEN 'awaiting_verified_recipient' ELSE 'intent_prepared' END AS state
                FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id LEFT JOIN hp_intent i ON i.allocation_id=a.id
                WHERE a.status='reserved' ORDER BY r.cycle,a.id LIMIT ? OFFSET ?""",(limit,offset))]
    @app.get('/v1/admin/wallet-ledger/users/{user_id}')
    def user_summary(user_id:PathId,admin:Admin):
        with store.tx() as c:
            check_admin(c,admin,'hp_user_summary_viewed',user_id)
            return summary(c,ledger,user_id)
)]
    account_number:Annotated[str,Field(pattern=r'^[0-9]{10}
    revision:Annotated[str,Field(pattern=r'^[a-f0-9]{64}$')]

def summary(c,ledger,user):
    store=ledger.store
    eligible=bool(store._one(c,'SELECT eligible FROM users WHERE id=?',(user,))['eligible'])
    bound=c.execute('SELECT 1 FROM hp_wallet_binding WHERE user_id=?',(user,)).fetchone() is not None
    received=c.execute('SELECT COALESCE(SUM(gross),0) AS gross,COALESCE(SUM(net),0) AS net,COALESCE(SUM(fee-organization_fee),0) AS fees FROM hp_credit WHERE user_id=?',(user,)).fetchone()
    totals=c.execute("""SELECT COALESCE(SUM(CASE WHEN a.kind='wallet' AND a.status='successful' THEN a.requested ELSE 0 END),0) AS goals,
        COALESCE(SUM(CASE WHEN a.kind='beneficiary' AND a.status='successful' THEN a.requested ELSE 0 END),0) AS paid,
        COALESCE(SUM(CASE WHEN a.status IN ('successful','reversed') THEN i.actual_fee ELSE 0 END),0) AS payout_fees,
        COALESCE(SUM(CASE WHEN a.status='reversed' THEN a.requested ELSE 0 END),0) AS reversed
        FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id LEFT JOIN hp_intent i ON i.allocation_id=a.id WHERE r.user_id=?""",(user,)).fetchone()
    balances={'salary':0,'reserved':0,'wallet':0}
    for a in c.execute('SELECT id,kind FROM accounts WHERE user_id=?',(user,)):
        balances[a['kind']]+=store._balance(c,a['id'])
    return {'currency':'NGN','eligible':eligible,'funding_account_bound':bound,'period':'all_history',
            'gross_received_minor':received['gross'],'net_received_minor':received['net'],
            'incoming_fees_minor':received['fees'],'payout_fees_minor':totals['payout_fees'],
            'beneficiary_settled_minor':totals['paid'],'reversed_principal_minor':totals['reversed'],
            'wallet_allocated_minor':totals['goals'],'salary_available_minor':balances['salary'],
            'reserved_minor':balances['reserved'],'wallet_balance_minor':balances['wallet']}

def register_wallet_api(app,ledger,auth,principal,bearer):
    store=ledger.store
    ledger.migrate()
    from .hepaid_worker import SCHEMA
    with store.tx() as c: c.execute(SCHEMA)
    User=Annotated[str,Depends(principal)]
    def administrator(credentials:Annotated[HTTPAuthorizationCredentials|None,Depends(bearer)]):
        return auth.resolve(credentials.credentials if credentials else '','admin')['id']
    Admin=Annotated[str,Depends(administrator)]
    def check_admin(c,admin,action,target):
        if not c.execute('SELECT 1 FROM administrators WHERE id=? AND active=1',(admin,)).fetchone():
            raise HTTPException(403,'ADMIN_REQUIRED')
        audit(c,'admin',admin,action,target)
    @app.get('/v1/wallet-ledger/summary')
    def my_summary(user:User):
        with store.connect() as c:
            c.execute('BEGIN'); return summary(c,ledger,user)
    @app.get('/v1/wallet-ledger/receipts')
    def receipts(user:User,limit:Limit=50,offset:Offset=0):
        with store.connect() as c:
            return [dict(x) for x in c.execute("""SELECT id,cycle,gross AS gross_minor,net AS net_minor,fee AS fee_minor,
                organization_fee AS organization_fee_minor,paid_at FROM hp_credit WHERE user_id=?
                ORDER BY paid_at DESC,id LIMIT ? OFFSET ?""",(user,limit,offset))]
    @app.post('/v1/wallet-ledger/preview')
    def preview(body:Preview,user:User):
        return ledger.preview(user,body.receipt_id,body.fee_caps)
    @app.post('/v1/wallet-ledger/runs',status_code=201)
    def start(body:Run,user:User):
        run=ledger.start(user,body.receipt_id,body.fee_caps,expected_revision=body.revision)
        return ledger.report(user,run)
    @app.get('/v1/wallet-ledger/runs')
    def runs(user:User,limit:Limit=50,offset:Offset=0):
        with store.connect() as c:
            return [dict(x) for x in c.execute('SELECT id,receipt_id,cycle FROM hp_run WHERE user_id=? ORDER BY cycle DESC,id LIMIT ? OFFSET ?',(user,limit,offset))]
    @app.get('/v1/wallet-ledger/runs/{run_id}')
    def run(run_id:PathId,user:User):
        return ledger.report(user,run_id)
    @app.get('/v1/wallet-ledger/transactions')
    def transactions(user:User,limit:Limit=50,offset:Offset=0):
        # Current transaction state; immutable journal statement remains separate.
        with store.connect() as c:
            return [dict(x) for x in c.execute("""SELECT 'salary' AS kind,id AS reference,cycle,gross AS requested_minor,
                 net AS actual_minor,fee-organization_fee AS charged_fee_minor,'successful' AS status
                 FROM hp_credit WHERE user_id=?
                 UNION ALL
                 SELECT a.kind,a.id,r.cycle,a.requested,
                   CASE WHEN a.status='successful' THEN a.requested ELSE 0 END,
                   CASE WHEN a.status IN ('successful','reversed') THEN COALESCE(i.actual_fee,0) ELSE 0 END,a.status
                 FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id LEFT JOIN hp_intent i ON i.allocation_id=a.id
                 WHERE r.user_id=? ORDER BY cycle DESC,kind,reference LIMIT ? OFFSET ?""",(user,user,limit,offset))]
    @app.get('/v1/admin/wallet-ledger/events')
    def events(admin:Admin,limit:Limit=50,offset:Offset=0):
        with store.tx() as c:
            check_admin(c,admin,'hp_event_queue_viewed','platform')
            return [dict(x) for x in c.execute("""SELECT i.event_id,i.event_type,i.received_at,
                COALESCE(w.state,'unclaimed') AS state,w.attempts,w.reason
                FROM hepaid_inbox i LEFT JOIN hp_event_work w ON w.event_id=i.event_id
                WHERE i.state='pending_review' ORDER BY i.received_at DESC,i.event_id LIMIT ? OFFSET ?""",(limit,offset))]
    @app.get('/v1/admin/wallet-ledger/reservations')
    def reservations(admin:Admin,limit:Limit=50,offset:Offset=0):
        with store.tx() as c:
            check_admin(c,admin,'hp_reservations_viewed','platform')
            return [dict(x) for x in c.execute("""SELECT a.id,r.user_id,a.destination_id,a.requested,a.fee_cap,
                CASE WHEN i.allocation_id IS NULL THEN 'awaiting_verified_recipient' ELSE 'intent_prepared' END AS state
                FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id LEFT JOIN hp_intent i ON i.allocation_id=a.id
                WHERE a.status='reserved' ORDER BY r.cycle,a.id LIMIT ? OFFSET ?""",(limit,offset))]
    @app.get('/v1/admin/wallet-ledger/users/{user_id}')
    def user_summary(user_id:PathId,admin:Admin):
        with store.tx() as c:
            check_admin(c,admin,'hp_user_summary_viewed',user_id)
            return summary(c,ledger,user_id)
)]
    account_name:Annotated[str,Field(min_length=1,max_length=200)]

class AutoPolicy(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    fee_caps:dict[Id,Cap]=Field(default_factory=dict,max_length=100)

class Run(Preview):
    revision:Annotated[str,Field(pattern=r'^[a-f0-9]{64}$')]

def summary(c,ledger,user):
    store=ledger.store
    eligible=bool(store._one(c,'SELECT eligible FROM users WHERE id=?',(user,))['eligible'])
    bound=c.execute('SELECT 1 FROM hp_wallet_binding WHERE user_id=?',(user,)).fetchone() is not None
    received=c.execute('SELECT COALESCE(SUM(gross),0) AS gross,COALESCE(SUM(net),0) AS net,COALESCE(SUM(fee-organization_fee),0) AS fees FROM hp_credit WHERE user_id=?',(user,)).fetchone()
    totals=c.execute("""SELECT COALESCE(SUM(CASE WHEN a.kind='wallet' AND a.status='successful' THEN a.requested ELSE 0 END),0) AS goals,
        COALESCE(SUM(CASE WHEN a.kind='beneficiary' AND a.status='successful' THEN a.requested ELSE 0 END),0) AS paid,
        COALESCE(SUM(CASE WHEN a.status IN ('successful','reversed') THEN i.actual_fee ELSE 0 END),0) AS payout_fees,
        COALESCE(SUM(CASE WHEN a.status='reversed' THEN a.requested ELSE 0 END),0) AS reversed
        FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id LEFT JOIN hp_intent i ON i.allocation_id=a.id WHERE r.user_id=?""",(user,)).fetchone()
    balances={'salary':0,'reserved':0,'wallet':0}
    for a in c.execute('SELECT id,kind FROM accounts WHERE user_id=?',(user,)):
        balances[a['kind']]+=store._balance(c,a['id'])
    return {'currency':'NGN','eligible':eligible,'funding_account_bound':bound,'period':'all_history',
            'gross_received_minor':received['gross'],'net_received_minor':received['net'],
            'incoming_fees_minor':received['fees'],'payout_fees_minor':totals['payout_fees'],
            'beneficiary_settled_minor':totals['paid'],'reversed_principal_minor':totals['reversed'],
            'wallet_allocated_minor':totals['goals'],'salary_available_minor':balances['salary'],
            'reserved_minor':balances['reserved'],'wallet_balance_minor':balances['wallet']}

def register_wallet_api(app,ledger,auth,principal,bearer):
    store=ledger.store
    ledger.migrate()
    from .hepaid_worker import SCHEMA
    with store.tx() as c: c.execute(SCHEMA)
    User=Annotated[str,Depends(principal)]
    def administrator(credentials:Annotated[HTTPAuthorizationCredentials|None,Depends(bearer)]):
        return auth.resolve(credentials.credentials if credentials else '','admin')['id']
    Admin=Annotated[str,Depends(administrator)]
    def check_admin(c,admin,action,target):
        if not c.execute('SELECT 1 FROM administrators WHERE id=? AND active=1',(admin,)).fetchone():
            raise HTTPException(403,'ADMIN_REQUIRED')
        audit(c,'admin',admin,action,target)
    @app.get('/v1/wallet-ledger/summary')
    def my_summary(user:User):
        with store.connect() as c:
            c.execute('BEGIN'); return summary(c,ledger,user)
    @app.get('/v1/wallet-ledger/receipts')
    def receipts(user:User,limit:Limit=50,offset:Offset=0):
        with store.connect() as c:
            return [dict(x) for x in c.execute("""SELECT id,cycle,gross AS gross_minor,net AS net_minor,fee AS fee_minor,
                organization_fee AS organization_fee_minor,paid_at FROM hp_credit WHERE user_id=?
                ORDER BY paid_at DESC,id LIMIT ? OFFSET ?""",(user,limit,offset))]
    @app.post('/v1/wallet-ledger/preview')
    def preview(body:Preview,user:User):
        return ledger.preview(user,body.receipt_id,body.fee_caps)
    @app.post('/v1/wallet-ledger/runs',status_code=201)
    def start(body:Run,user:User):
        run=ledger.start(user,body.receipt_id,body.fee_caps,expected_revision=body.revision)
        return ledger.report(user,run)
    @app.get('/v1/wallet-ledger/runs')
    def runs(user:User,limit:Limit=50,offset:Offset=0):
        with store.connect() as c:
            return [dict(x) for x in c.execute('SELECT id,receipt_id,cycle FROM hp_run WHERE user_id=? ORDER BY cycle DESC,id LIMIT ? OFFSET ?',(user,limit,offset))]
    @app.get('/v1/wallet-ledger/runs/{run_id}')
    def run(run_id:PathId,user:User):
        return ledger.report(user,run_id)
    @app.get('/v1/wallet-ledger/transactions')
    def transactions(user:User,limit:Limit=50,offset:Offset=0):
        # Current transaction state; immutable journal statement remains separate.
        with store.connect() as c:
            return [dict(x) for x in c.execute("""SELECT 'salary' AS kind,id AS reference,cycle,gross AS requested_minor,
                 net AS actual_minor,fee-organization_fee AS charged_fee_minor,'successful' AS status
                 FROM hp_credit WHERE user_id=?
                 UNION ALL
                 SELECT a.kind,a.id,r.cycle,a.requested,
                   CASE WHEN a.status='successful' THEN a.requested ELSE 0 END,
                   CASE WHEN a.status IN ('successful','reversed') THEN COALESCE(i.actual_fee,0) ELSE 0 END,a.status
                 FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id LEFT JOIN hp_intent i ON i.allocation_id=a.id
                 WHERE r.user_id=? ORDER BY cycle DESC,kind,reference LIMIT ? OFFSET ?""",(user,user,limit,offset))]
    @app.get('/v1/admin/wallet-ledger/events')
    def events(admin:Admin,limit:Limit=50,offset:Offset=0):
        with store.tx() as c:
            check_admin(c,admin,'hp_event_queue_viewed','platform')
            return [dict(x) for x in c.execute("""SELECT i.event_id,i.event_type,i.received_at,
                COALESCE(w.state,'unclaimed') AS state,w.attempts,w.reason
                FROM hepaid_inbox i LEFT JOIN hp_event_work w ON w.event_id=i.event_id
                WHERE i.state='pending_review' ORDER BY i.received_at DESC,i.event_id LIMIT ? OFFSET ?""",(limit,offset))]
    @app.get('/v1/admin/wallet-ledger/reservations')
    def reservations(admin:Admin,limit:Limit=50,offset:Offset=0):
        with store.tx() as c:
            check_admin(c,admin,'hp_reservations_viewed','platform')
            return [dict(x) for x in c.execute("""SELECT a.id,r.user_id,a.destination_id,a.requested,a.fee_cap,
                CASE WHEN i.allocation_id IS NULL THEN 'awaiting_verified_recipient' ELSE 'intent_prepared' END AS state
                FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id LEFT JOIN hp_intent i ON i.allocation_id=a.id
                WHERE a.status='reserved' ORDER BY r.cycle,a.id LIMIT ? OFFSET ?""",(limit,offset))]
    @app.get('/v1/admin/wallet-ledger/users/{user_id}')
    def user_summary(user_id:PathId,admin:Admin):
        with store.tx() as c:
            check_admin(c,admin,'hp_user_summary_viewed',user_id)
            return summary(c,ledger,user_id)

    @app.get('/v1/wallet-ledger/beneficiaries/{destination_id}/recipient')
    def recipient(destination_id:PathId,user:User):
        return authorizations.recipient(user,destination_id)
    @app.put('/v1/wallet-ledger/beneficiaries/{destination_id}/consent')
    def approve(destination_id:PathId,body:Consent,user:User):
        authorizations.approve(user,destination_id,body.bank_code,body.account_number,body.account_name)
        return {'approved':True}
    @app.delete('/v1/wallet-ledger/beneficiaries/{destination_id}/consent')
    def revoke(destination_id:PathId,user:User):
        authorizations.revoke(user,destination_id)
        return {'approved':False}
    @app.put('/v1/wallet-ledger/automation')
    def enable(body:AutoPolicy,user:User):
        authorizations.enable(user,body.fee_caps)
        return {'enabled':True}
    @app.delete('/v1/wallet-ledger/automation')
    def disable(user:User):
        authorizations.disable(user)
        return {'enabled':False}
    @app.get('/v1/wallet-ledger/automation')
    def policy(user:User):
        import json
        with store.connect() as c:
            row=c.execute('SELECT enabled,effective_at,fee_caps FROM hp_auto_policy WHERE user_id=?',(user,)).fetchone()
            if not row: return {'enabled':False,'fee_caps':{}}
            return {'enabled':bool(row['enabled']),'effective_at':row['effective_at'],'fee_caps':json.loads(row['fee_caps'])}
    @app.get('/v1/admin/wallet-ledger/outbound')
    def outbound(admin:Admin,limit:Limit=50,offset:Offset=0):
        with store.tx() as c:
            check_admin(c,admin,'hp_outbound_viewed','platform')
            return [dict(x) for x in c.execute("""SELECT q.allocation_id,q.state,q.reason,q.observed_status,q.observed_fee
                FROM hp_outbound q ORDER BY q.allocation_id LIMIT ? OFFSET ?""",(limit,offset))]
