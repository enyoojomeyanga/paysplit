"""Customer and admin API for the segregated ledger; explicit sandbox injection."""
from typing import Annotated,Literal
from datetime import date
from fastapi.responses import Response
from . import wallet_reporting as wr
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

class DestinationDetails(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    name:Annotated[str,Field(min_length=1,max_length=80)]
    category:Annotated[str,Field(min_length=1,max_length=30)]
    target:Annotated[int,Field(strict=True,ge=1,le=MAX_MINOR)]|None=None
    description:Annotated[str,Field(max_length=500)]=''
    narration:Annotated[str,Field(max_length=100)]=''

class NewDestination(DestinationDetails):
    kind:Literal['wallet','beneficiary']

class RuleProposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    method:Literal['fixed','percentage']
    value:Annotated[int,Field(strict=True,ge=1,le=MAX_MINOR)]
    priority:Annotated[int,Field(strict=True,ge=1,le=10)]
    active:bool=False
    name:Annotated[str,Field(max_length=80)]|None=None

class ReviewedRule(RuleProposal):
    revision:Annotated[str,Field(pattern=r'^[a-f0-9]{64}$')]

class Preferences(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    salary_day:Annotated[int,Field(strict=True,ge=1,le=31)]
    optional_reminders:bool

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
    from .configuration import Configuration
    config=Configuration(ledger); config.migrate()
    from .rule_review import RuleReview
    rule_review=RuleReview(ledger)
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
    def transactions(user:User,kind:Literal['salary','wallet','beneficiary']|None=None,
                     status:Annotated[str|None,Query(max_length=40)]=None,
                     destination:Annotated[str|None,Query(max_length=100)]=None,
                     search:Annotated[str|None,Query(max_length=100)]=None,
                     start:date|None=None,end:date|None=None,limit:Limit=50,offset:Offset=0):
        with store.connect() as c:
            c.execute('BEGIN')
            return wr.history(c,user,kind=kind,status=status,destination=destination,search=search,start=start,end=end,limit=limit,offset=offset)

    @app.get('/v1/wallet-ledger/transactions/{kind}/{reference}')
    def transaction(kind:Literal['salary','wallet','beneficiary'],reference:PathId,user:User):
        with store.connect() as c:
            return wr.detail(c,user,kind,reference)

    @app.get('/v1/wallet-ledger/transactions/{kind}/{reference}/receipt.pdf')
    def receipt(kind:Literal['salary','wallet','beneficiary'],reference:PathId,user:User):
        with store.connect() as c:
            row=wr.detail(c,user,kind,reference)
        if not row['receipt_available']:
            raise HTTPException(409,'RECEIPT_NOT_AVAILABLE')
        return Response(wr.receipt(row),media_type='application/pdf',
                        headers={'Content-Disposition':'attachment; filename="paysplit-receipt.pdf"','Cache-Control':'no-store'})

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


    @app.get('/v1/admin/wallet-ledger/users')
    def users(admin:Admin,limit:Limit=50,offset:Offset=0,search:Annotated[str,Query(max_length=100)]=''):
        with store.tx() as c:
            check_admin(c,admin,'hp_users_viewed','platform')
            return [dict(x) for x in c.execute("""SELECT u.id,u.eligible,i.email,i.first_name,i.last_name,
                EXISTS(SELECT 1 FROM hp_wallet_binding b WHERE b.user_id=u.id) AS funding_account_bound,
                COALESCE((SELECT SUM(s.gross) FROM hp_credit s WHERE s.user_id=u.id),0) AS gross_received_minor
                FROM users u JOIN auth_identities i ON i.id=u.id AND i.role='customer'
                WHERE lower(u.id||' '||i.first_name||' '||i.last_name||' '||i.email) LIKE lower(?) ESCAPE '!'
                ORDER BY u.id LIMIT ? OFFSET ?""",('%'+search.replace('!','!!').replace('%','!%').replace('_','!_')+'%',limit,offset))]


    @app.get('/v1/wallet-ledger/destinations')
    def destination_list(user:User,kind:Literal['wallet','beneficiary'],limit:Limit=50,offset:Offset=0):
        return config.list(user,kind,limit,offset)

    @app.post('/v1/wallet-ledger/destinations',status_code=201)
    def create_destination(body:NewDestination,user:User):
        return config.create(user,**body.model_dump())

    @app.get('/v1/wallet-ledger/destinations/{destination_id}')
    def destination_details(destination_id:PathId,user:User):
        return config.detail(user,destination_id)

    @app.put('/v1/wallet-ledger/destinations/{destination_id}')
    def edit_destination(destination_id:PathId,body:DestinationDetails,user:User):
        return config.update(user,destination_id,**body.model_dump())

    @app.delete('/v1/wallet-ledger/destinations/{destination_id}')
    def archive_destination(destination_id:PathId,user:User):
        config.archive(user,destination_id)
        return {'archived':True}

    @app.get('/v1/wallet-ledger/preferences')
    def preferences(user:User):
        return config.preferences(user)

    @app.put('/v1/wallet-ledger/preferences')
    def save_preferences(body:Preferences,user:User):
        return config.set_preferences(user,body.salary_day,body.optional_reminders)

    @app.get('/v1/admin/wallet-ledger/overview')
    def overview(admin:Admin):
        with store.tx() as c:
            check_admin(c,admin,'hp_overview_viewed','platform')
            totals=c.execute("""SELECT COUNT(*) AS registered,
              COALESCE(SUM(CASE WHEN u.eligible=1 THEN 1 ELSE 0 END),0) AS verified,
              COALESCE(SUM(CASE WHEN u.eligible=0 THEN 1 ELSE 0 END),0) AS unverified
              FROM users u JOIN auth_identities a ON a.id=u.id WHERE a.role='customer'""").fetchone()
            gross=c.execute('SELECT COALESCE(SUM(gross),0) FROM hp_credit').fetchone()[0]
            return {**dict(totals),'gross_received_minor':gross}


    @app.get('/v1/admin/wallet-ledger/users/{user_id}/transactions')
    def admin_history(user_id:PathId,admin:Admin,kind:Literal['salary','wallet','beneficiary']|None=None,
                      status:Annotated[str|None,Query(max_length=40)]=None,start:date|None=None,end:date|None=None,
                      limit:Limit=50,offset:Offset=0):
        with store.tx() as c:
            check_admin(c,admin,'hp_customer_transactions_viewed',user_id)
            store._one(c,'SELECT id FROM users WHERE id=?',(user_id,))
            return wr.history(c,user_id,kind=kind,status=status,start=start,end=end,limit=limit,offset=offset)

    @app.get('/v1/admin/wallet-ledger/salary-receipts')
    def admin_salary(admin:Admin,user_id:Annotated[str|None,Query(max_length=100)]=None,
                     cycle:Annotated[str|None,Query(max_length=7)]=None,limit:Limit=50,offset:Offset=0):
        with store.tx() as c:
            check_admin(c,admin,'hp_salary_receipts_viewed','platform')
            sql='SELECT id,user_id,cycle,gross AS gross_minor,net AS net_minor,fee AS fee_minor,paid_at FROM hp_credit WHERE 1=1'
            args=[]
            if user_id is not None: sql+=' AND user_id=?'; args.append(user_id)
            if cycle is not None: sql+=' AND cycle=?'; args.append(cycle)
            return [dict(x) for x in c.execute(sql+' ORDER BY paid_at DESC,id LIMIT ? OFFSET ?',(*args,limit,offset))]

    @app.get('/v1/admin/wallet-ledger/runs/{run_id}')
    def admin_run(run_id:PathId,admin:Admin):
        with store.tx() as c:
            check_admin(c,admin,'hp_run_viewed',run_id)
            user=store._one(c,'SELECT user_id FROM hp_run WHERE id=?',(run_id,))['user_id']
        return ledger.report(user,run_id)

    @app.get('/v1/admin/wallet-ledger/users/{user_id}/configuration')
    def admin_configuration(user_id:PathId,admin:Admin):
        with store.tx() as c:
            check_admin(c,admin,'hp_user_configuration_viewed',user_id)
            store._one(c,'SELECT id FROM users WHERE id=?',(user_id,))
            ids=c.execute("""SELECT d.id FROM destinations d LEFT JOIN hp_destination_details m ON m.destination_id=d.id
                WHERE d.user_id=? AND COALESCE(m.archived,0)=0 ORDER BY d.id LIMIT 100""",(user_id,)).fetchall()
            return [config._detail(c,user_id,x['id']) for x in ids]


    @app.post('/v1/wallet-ledger/destinations/{destination_id}/rule/review')
    def review_rule(destination_id:PathId,body:RuleProposal,user:User):
        return rule_review.review(user,destination_id,**body.model_dump())

    @app.put('/v1/wallet-ledger/destinations/{destination_id}/rule/reviewed')
    def save_reviewed_rule(destination_id:PathId,body:ReviewedRule,user:User):
        return rule_review.save(user,destination_id,**body.model_dump())
