"""Signed synthetic event tests; exercise actual SQLite/PostgreSQL journals."""
import hashlib
import hmac
import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from uuid import uuid4
import pytest
from paysplit.store import Store
from paysplit.domain import DomainError
from paysplit.hepaid_webhooks import HePaidInbox,HePaidSignature
from paysplit.hepaid_ledger import WalletLedger
from paysplit.hepaid_http import HePaidError

NOW=1796925600
SECRET='whsec_test_fixture_not_real'
USER='alice'
RECIPIENT={'bankCode':'058','accountNumber':'0000000001','accountName':'Sandbox Recipient'}
SCOPE={'mode':'Test','currency':'NGN','productId':'product-1','organizationId':'org-1'}

@pytest.fixture(params=['sqlite','postgres'])
def env(request,tmp_path):
    schema=None
    if request.param=='sqlite':
        store=Store(tmp_path/'wallet.db')
    else:
        dsn=os.environ.get('PAY_SPLIT_TEST_DATABASE_URL')
        if not dsn: pytest.skip('PostgreSQL test DSN missing')
        import psycopg
        from psycopg import sql
        from paysplit.postgres import PostgresStore
        schema='ps_hp_ledger_'+uuid4().hex
        store=PostgresStore(dsn,schema); store.migrate()
    try:
        store.fixture_user(USER,True)
        store.fixture_user('bob',True)
        ledger=WalletLedger(store); ledger.migrate()
        ledger.bind(USER,reference='wallet-alice',provider_id='wallet-1',
                    product_id='product-1',organization_id='org-1')
        inbox=HePaidInbox(store,HePaidSignature(SECRET,clock=lambda:NOW))
        yield store,ledger,inbox
    finally:
        if schema:
            with psycopg.connect(dsn,autocommit=True) as c:
                c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

def signed(inbox,eid,kind,data):
    event={'id':eid,'type':kind,'mode':'Test','createdAt':'2026-12-10T12:00:00+00:00','data':data}
    body=json.dumps(event).encode()
    signature=hmac.new(SECRET.encode(),str(NOW).encode()+b'.'+body,hashlib.sha256).hexdigest()
    inbox.receive(body,(('HePaid-Signature',f't={NOW},v1={signature}'),
                        ('HePaid-Event-Id',eid),('HePaid-Event-Type',kind)))

def incoming(env,eid='credit-event',ref='credit-1',payer='Recipient',gross=250000,fee=3750):
    _,_,inbox=env
    wallet={**SCOPE,'id':'wallet-1','reference':'wallet-alice','status':'Active',
            'customer':{'externalId':USER},'link':None}
    payment={**SCOPE,'id':'provider-'+ref,'reference':ref,'status':'Succeeded','paymentMethod':'BankTransfer',
             'source':'Wallet','walletId':'wallet-1','amountPaid':gross,'fee':fee,'feePaidBy':payer,
             'amountRefunded':0,'paidAt':'2026-12-10T12:00:00+00:00'}
    signed(inbox,eid,'wallet.credited',{'transaction':payment,'wallet':wallet})
    client=Mock(); client.wallet.return_value=wallet; client.verify.return_value=payment
    return client

def rules(store):
    store.add_destination(USER,'bank','beneficiary')
    store.save_rule(USER,'bank-rule','bank','percentage',4000,1,True)
    store.add_destination(USER,'goal','wallet')
    store.save_rule(USER,'goal-rule','goal','fixed',50000,2,True)

def prepare(env,cap=3000):
    store,ledger,_=env
    rules(store)
    receipt=ledger.credit(incoming(env),'credit-event',USER)
    run=ledger.start(USER,receipt,{'bank':cap})
    a=ledger.report(USER,run)['allocations'][0]
    ref=ledger.bind_intent(USER,a['id'],RECIPIENT)
    return run,a['id'],ref

def transfer(env,ref,status,eid,fee=2500,**changes):
    _,_,inbox=env
    data={**SCOPE,'reference':ref,'id':'remote-'+ref,'status':status,'amount':100000,
          'fee':fee,'recipient':RECIPIENT,'sourceWallet':'wallet-alice'} | changes
    event={'Succeeded':'transfer.succeeded','Failed':'transfer.failed','Reversed':'transfer.reversed'}[status]
    signed(inbox,eid,event,data)
    client=Mock(); client.transfer.return_value=data
    return client

def test_gross_percentage_net_reservation_and_success(env):
    store,ledger,_=env
    run,aid,ref=prepare(env)
    report=ledger.report(USER,run)
    assert report['gross']==250000 and report['net']==246250 and report['fee']==3750
    assert report['allocations'][0]['requested']==100000
    assert report['balances']=={'salary:alice':143250,'reserved:alice':103000,'wallet:goal':0}
    assert not ledger.verify()
    c=transfer(env,ref,'Succeeded','success-event')
    assert ledger.outcome(c,'success-event',USER,aid)=='successful'
    report=ledger.report(USER,run)
    assert report['balances']=={'salary:alice':93750,'reserved:alice':0,'wallet:goal':50000}
    assert report['status']=='successful'
    assert report['allocations'][0]['actual_fee']==2500
    assert not ledger.verify()
    assert ledger.outcome(c,'success-event',USER,aid)=='successful'
    assert ledger.report(USER,run)==report

def test_failure_releases_full_cap(env):
    _,ledger,_=env
    run,aid,ref=prepare(env)
    c=transfer(env,ref,'Failed','failure-event')
    assert ledger.outcome(c,'failure-event',USER,aid)=='failed'
    report=ledger.report(USER,run)
    assert report['balances']=={'salary:alice':196250,'reserved:alice':0,'wallet:goal':50000}
    assert report['status']=='partially_completed'
    assert not ledger.verify()

def test_reversal_adds_compensation_once(env):
    store,ledger,_=env
    run,aid,ref=prepare(env)
    success=transfer(env,ref,'Succeeded','success-event')
    ledger.outcome(success,'success-event',USER,aid)
    reversed_client=transfer(env,ref,'Reversed','reverse-event')
    assert ledger.outcome(reversed_client,'reverse-event',USER,aid)=='reversed'
    report=ledger.report(USER,run)
    assert report['balances']=={'salary:alice':193750,'reserved:alice':0,'wallet:goal':50000}
    assert report['status']=='partially_completed'
    assert ledger.outcome(reversed_client,'reverse-event',USER,aid)=='reversed'
    # A late retry of success is reviewed against current reversed truth.
    assert ledger.outcome(reversed_client,'success-event',USER,aid)=='reversed'
    assert ledger.report(USER,run)==report
    with store.connect() as db:
        assert db.execute('SELECT count(*) FROM journals WHERE id=?',('hp-reverse:'+aid,)).fetchone()[0]==1
    assert not ledger.verify()

def test_reversed_first_keeps_fee_and_never_resends(env):
    _,ledger,_=env
    run,aid,ref=prepare(env)
    c=transfer(env,ref,'Reversed','reverse-event')
    ledger.outcome(c,'reverse-event',USER,aid)
    assert ledger.report(USER,run)['balances']=={'salary:alice':193750,'reserved:alice':0,'wallet:goal':50000}
    assert not ledger.verify()

def test_fee_cap_exceeded_keeps_reservation(env):
    _,ledger,_=env
    run,aid,ref=prepare(env,cap=1000)
    before=ledger.report(USER,run)
    c=transfer(env,ref,'Succeeded','success-event')
    with pytest.raises(DomainError,match='FEE_EXCEEDS_AUTHORIZATION'):
        ledger.outcome(c,'success-event',USER,aid)
    assert ledger.report(USER,run)==before
    assert not ledger.verify()

def test_insufficient_fee_and_missing_authorization_continue(env):
    store,ledger,_=env
    rules(store)
    receipt=ledger.credit(incoming(env),'credit-event',USER)
    run=ledger.start(USER,receipt,{'bank':150000})
    report=ledger.report(USER,run)
    assert report['allocations'][0]['status']=='skipped_insufficient'
    assert report['allocations'][1]['status']=='successful'
    assert report['balances']['salary:alice']==196250
    assert not ledger.verify()

def test_missing_fee_authorization_and_duplicate_cycle(env):
    store,ledger,_=env
    rules(store)
    receipt=ledger.credit(incoming(env),'credit-event',USER)
    run=ledger.start(USER,receipt,{})
    assert ledger.report(USER,run)['allocations'][0]['status']=='skipped_fee_unapproved'
    assert ledger.start(USER,receipt,{'bank':0})==run
    second=ledger.credit(incoming(env,'second-event','credit-2'),'second-event',USER)
    with pytest.raises(DomainError,match='CYCLE_ALREADY_CLAIMED'):
        ledger.start(USER,second,{'bank':0})
    assert not ledger.verify()

def test_org_fee_and_credit_dedup(env):
    store,ledger,_=env
    c=incoming(env,payer='Organization')
    ids=list(ThreadPoolExecutor(max_workers=3).map(lambda _:ledger.credit(c,'credit-event',USER),range(4)))
    assert len(set(ids))==1
    second=ledger.credit(incoming(env,'retry-event',payer='Organization'),'retry-event',USER)
    assert second==ids[0]
    with store.connect() as db:
        row=db.execute('SELECT gross,net,organization_fee FROM hp_credit').fetchone()
        assert (row['gross'],row['net'],row['organization_fee'])==(250000,250000,3750)
        assert db.execute('SELECT count(*) FROM hp_credit').fetchone()[0]==1
    assert not ledger.verify()

def test_legacy_and_cross_user_paths_blocked(env):
    store,ledger,_=env
    run,aid,ref=prepare(env)
    with pytest.raises(sqlite3.IntegrityError):
        store.fixture_confirm_salary(USER,'legacy','2026-12',100)
    with pytest.raises(DomainError):
        ledger.bind_intent('bob',aid,RECIPIENT)
    with pytest.raises(DomainError):
        ledger.report('bob',run)
    c=transfer(env,ref,'Succeeded','success-event',sourceWallet='other-wallet')
    with pytest.raises(HePaidError): ledger.outcome(c,'success-event',USER,aid)
    assert not ledger.verify()


def test_preview_revision_and_fee_authorization(env):
    store,ledger,_=env
    rules(store)
    receipt=ledger.credit(incoming(env),'credit-event',USER)
    preview=ledger.preview(USER,receipt,{'bank':3000})
    assert preview['rows'][0]['requested_minor']==100000
    assert preview['remaining_minor']==93250
    with pytest.raises(DomainError,match='PREVIEW_STALE'):
        ledger.start(USER,receipt,{'bank':2000},expected_revision=preview['revision'])
    store.save_rule(USER,'goal-rule','goal','fixed',40000,2,True)
    with pytest.raises(DomainError,match='PREVIEW_STALE'):
        ledger.start(USER,receipt,{'bank':3000},expected_revision=preview['revision'])
    updated=ledger.preview(USER,receipt,{'bank':3000})
    run=ledger.start(USER,receipt,{'bank':3000},expected_revision=updated['revision'])
    assert ledger.report(USER,run)['balances']['reserved:alice']==103000

def test_event_worker_credit_and_unknown_review(env):
    from paysplit.hepaid_worker import EventWorker
    store,ledger,inbox=env
    c=incoming(env)
    worker=EventWorker(ledger,c,clock=lambda:NOW); worker.migrate()
    assert worker.work_once()
    assert not worker.work_once()
    with store.connect() as db:
        assert db.execute('SELECT state FROM hp_event_work').fetchone()[0]=='done'
        assert db.execute('SELECT count(*) FROM hp_credit').fetchone()[0]==1
    signed(inbox,'unknown-event','wallet.linked',{})
    assert worker.work_once()
    with store.connect() as db:
        assert db.execute("SELECT state FROM hp_event_work WHERE event_id='unknown-event'").fetchone()[0]=='review'
    assert not ledger.verify()

def test_worker_retry_and_lease_fencing(env):
    from paysplit.hepaid_worker import EventWorker
    store,ledger,_=env
    c=incoming(env); now=[NOW]
    c.verify.side_effect=HePaidError('transport_outcome_unknown')
    worker=EventWorker(ledger,c,clock=lambda:now[0],lease_seconds=5,max_attempts=3)
    worker.migrate()
    assert worker.work_once()
    assert not worker.work_once()
    now[0]+=2
    first=worker.claim()
    assert first is not None
    now[0]+=6
    second=worker.claim()
    assert second is not None and second[1]!=first[1]
    assert not worker.finish(first,'done')
    c.verify.side_effect=None
    worker.process(second[0])
    assert worker.finish(second,'done')
    assert not worker.work_once()
    assert not ledger.verify()

def test_worker_transfer_settlement_and_review(env):
    from paysplit.hepaid_worker import EventWorker
    store,ledger,_=env
    run,aid,ref=prepare(env)
    c=transfer(env,ref,'Succeeded','success-event')
    worker=EventWorker(ledger,c,clock=lambda:NOW)
    worker.migrate()
    # Existing credit was already posted directly; its review can be repeated safely.
    # Use its independent provider response for this first inbox event.
    original=incoming(env)
    c.wallet.return_value=original.wallet.return_value
    c.verify.return_value=original.verify.return_value
    assert worker.work_once()
    assert worker.work_once()
    assert ledger.report(USER,run)['status']=='successful'
    assert not ledger.verify()


def test_wallet_api_authentication_preview_and_reporting(env):
    from fastapi.testclient import TestClient
    from paysplit.auth import Auth
    from paysplit.api import create_app
    store,ledger,inbox=env
    class Mail:
        def __init__(self): self.code=None
        def send(self,email,purpose,token=None):
            if purpose=='verify': self.code=token
    mail=Mail()
    auth=Auth(store,mail,clock=lambda:NOW)
    app=create_app(store,auth=auth,hepaid_inbox=inbox,wallet_ledger=ledger)
    password='a long test password'
    with TestClient(app) as c:
        index=c.get('/')
        assert index.status_code==200 and 'PaySplit' in index.text
        assert "script-src 'self'" in index.headers['Content-Security-Policy']
        assert index.headers['Cache-Control']=='no-store'
        assert c.get('/web-assets/app.js').status_code==200
        assert c.get('/web-assets/styles.css').status_code==200
        assert c.get('/v1/wallet-ledger/summary').status_code==401
        def register(email):
            body={'email':email,'first_name':'Test','last_name':'User','password':password,'confirm_password':password}
            assert c.post('/v1/auth/register',json=body).status_code==202
            assert c.post('/v1/auth/verify-email',json={'token':mail.code}).status_code==200
            login=c.post('/v1/auth/login',json={'email':email,'password':password})
            assert login.status_code==200
            header={'Authorization':'Bearer '+login.json()['access_token']}
            return header,c.get('/v1/auth/me',headers=header).json()['id']
        headers,user=register('wallet-api@example.com')
        other,bob=register('wallet-other@example.com')
        store.fixture_eligibility(user,True)
        ledger.bind(user,reference='wallet-api',provider_id='wallet-api-id',
                    product_id='product-1',organization_id='org-1')
        wallet={**SCOPE,'id':'wallet-api-id','reference':'wallet-api','status':'Active',
                'customer':{'externalId':user},'link':None}
        payment={**SCOPE,'id':'api-credit-id','reference':'api-credit-ref','status':'Succeeded',
                 'paymentMethod':'BankTransfer','source':'Wallet','walletId':'wallet-api-id',
                 'amountPaid':250000,'fee':3750,'feePaidBy':'Recipient','amountRefunded':0,
                 'paidAt':'2026-12-10T12:00:00+00:00'}
        signed(inbox,'api-credit-event','wallet.credited',{'transaction':payment,'wallet':wallet})
        remote=Mock(); remote.wallet.return_value=wallet; remote.verify.return_value=payment
        receipt=ledger.credit(remote,'api-credit-event',user)
        store.add_destination(user,'api-goal','wallet')
        store.save_rule(user,'api-rule','api-goal','fixed',50000,1,True)
        assert c.get('/v1/me/summary',headers=headers).status_code==404
        assert c.get('/v1/salary-receipts',headers=headers).status_code==404
        summary=c.get('/v1/wallet-ledger/summary',headers=headers).json()
        assert summary['gross_received_minor']==250000
        assert summary['net_received_minor']==246250
        assert summary['incoming_fees_minor']==3750
        assert c.get('/v1/wallet-ledger/receipts',headers=other).json()==[]
        body={'receipt_id':receipt,'fee_caps':{}}
        preview=c.post('/v1/wallet-ledger/preview',json=body,headers=headers)
        assert preview.status_code==200
        assert preview.json()['remaining_minor']==196250
        assert c.post('/v1/wallet-ledger/runs',json={**body,'revision':'0'*64},headers=headers).status_code==409
        started=c.post('/v1/wallet-ledger/runs',json={**body,'revision':preview.json()['revision']},headers=headers)
        assert started.status_code==201
        run=started.json()['id']
        assert c.get('/v1/wallet-ledger/runs/'+run,headers=other).status_code==404
        assert c.get('/v1/wallet-ledger/summary',headers=headers).json()['wallet_balance_minor']==50000
        assert len(c.get('/v1/wallet-ledger/transactions',headers=headers).json())==2
        assert c.get('/v1/admin/wallet-ledger/events',headers=headers).status_code==403
        auth.provision_admin('wallet-admin@example.com','Test','Admin',password)
        assert c.post('/v1/auth/verify-email',json={'token':mail.code}).status_code==200
        token=c.post('/v1/auth/login',json={'email':'wallet-admin@example.com','password':password}).json()['access_token']
        admin={'Authorization':'Bearer '+token}
        assert c.get('/v1/admin/wallet-ledger/events',headers=admin).status_code==200
        directory=c.get('/v1/admin/wallet-ledger/users',headers=admin)
        assert directory.status_code==200
        assert any(r['id']==user and r['gross_received_minor']==250000 for r in directory.json())
        assert c.get('/v1/admin/wallet-ledger/users',headers=headers).status_code==403
        assert c.get('/v1/admin/wallet-ledger/users/'+user,headers=admin).json()['wallet_balance_minor']==50000
        assert c.get('/v1/wallet-ledger/summary',headers=admin).status_code==403
    assert not ledger.verify()


def approved_run(env,*,automatic=True,cap=3000):
    from paysplit.hepaid_authorizations import Authorizations
    from datetime import datetime,timezone
    store,ledger,_=env
    authz=Authorizations(ledger,clock=lambda:datetime(2026,12,9,tzinfo=timezone.utc))
    authz.migrate()
    rules(store)
    client=Mock(); client.resolve_bank_account.return_value=RECIPIENT
    authz.resolve(client,USER,'bank','058','0000000001')
    authz.approve(USER,'bank','058','0000000001','Sandbox Recipient')
    if automatic: authz.enable(USER,{'bank':cap})
    receipt=ledger.credit(incoming(env),'credit-event',USER)
    if automatic:
        runs=authz.schedule(); assert len(runs)==1
        run=runs[0]
        assert authz.schedule()==[]
    else:
        preview=ledger.preview(USER,receipt,{'bank':cap})
        run=authz.manual_start(USER,receipt,{'bank':cap},preview['revision'])
    return authz,run,ledger.report(USER,run)['allocations'][0]['id']

def test_outbound_real_transport_blocked(env):
    from paysplit.hepaid_outbound import Outbound
    store,ledger,_=env
    _,run,aid=approved_run(env)
    remote=Mock()
    with pytest.raises(ValueError): Outbound(ledger,remote,allow_fixture_dispatch=True)
    worker=Outbound(ledger,remote); worker.migrate()
    assert worker.prepare()==1
    assert not worker.dispatch_once()
    assert worker.reconcile(aid)=='blocked_fee'
    assert not remote.method_calls
    assert ledger.report(USER,run)['balances']['reserved:alice']==103000

def test_fixture_dispatch_and_signed_settlement(env):
    from paysplit.hepaid_outbound import Outbound,LocalTransferGateway
    from paysplit.hepaid_worker import EventWorker
    store,ledger,inbox=env
    _,run,aid=approved_run(env,automatic=False)
    gateway=LocalTransferGateway(store,fee_minor=2500)
    worker=Outbound(ledger,gateway,allow_fixture_dispatch=True); worker.migrate()
    assert worker.prepare()==1 and worker.prepare()==0
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(lambda _:worker.dispatch_once(),range(4)))
    assert sum(results)==1 and gateway.calls==1
    ref='hp-payout-'+aid
    assert gateway.transfer(ref)['status']=='Pending'
    assert ledger.report(USER,run)['status']=='pending'
    gateway.fixture_status(ref,'Succeeded')
    assert worker.reconcile(aid)=='awaiting_event'
    assert ledger.report(USER,run)['status']=='pending'
    signed(inbox,'fixture-transfer-event','transfer.succeeded',gateway.transfer(ref))
    assert ledger.outcome(gateway,'fixture-transfer-event',USER,aid)=='successful'
    assert worker.reconcile(aid)=='done'
    assert ledger.report(USER,run)['balances']=={'salary:alice':93750,'reserved:alice':0,'wallet:goal':50000}
    assert not ledger.verify()

def test_uncertain_dispatch_never_resends(env):
    from paysplit.hepaid_outbound import Outbound,LocalTransferGateway
    store,ledger,_=env
    _,run,aid=approved_run(env)
    gateway=LocalTransferGateway(store,fee_minor=2500)
    gateway.timeout_after_commit=True
    worker=Outbound(ledger,gateway,allow_fixture_dispatch=True); worker.migrate()
    assert worker.prepare()==1
    assert worker.dispatch_once()
    assert not worker.dispatch_once()
    assert gateway.calls==1
    assert worker.reconcile(aid)=='awaiting_event'
    assert ledger.report(USER,run)['balances']['reserved:alice']==103000

def test_revocation_and_fee_cap_block_submission(env):
    from paysplit.hepaid_outbound import Outbound,LocalTransferGateway
    store,ledger,_=env
    authz,run,aid=approved_run(env)
    gateway=LocalTransferGateway(store,fee_minor=2500)
    worker=Outbound(ledger,gateway,allow_fixture_dispatch=True); worker.migrate()
    assert worker.prepare()==1
    authz.revoke(USER,'bank')
    assert not worker.dispatch_once()
    assert gateway.calls==0
    with store.connect() as c:
        assert c.execute('SELECT reason FROM hp_outbound').fetchone()[0]=='CONSENT_REVOKED'
    assert ledger.report(USER,run)['balances']['reserved:alice']==103000

def test_fixture_fee_ceiling_blocks_before_submit(env):
    from paysplit.hepaid_outbound import Outbound,LocalTransferGateway
    store,ledger,_=env
    _,run,aid=approved_run(env,cap=1000)
    gateway=LocalTransferGateway(store,fee_minor=2500)
    worker=Outbound(ledger,gateway,allow_fixture_dispatch=True); worker.migrate()
    assert worker.prepare()==1
    assert not worker.dispatch_once()
    assert gateway.calls==0
    assert worker.reconcile(aid)=='blocked_fee'

def test_recipient_and_policy_checks(env):
    from paysplit.hepaid_authorizations import Authorizations
    from datetime import datetime,timezone
    store,ledger,_=env
    authz=Authorizations(ledger,clock=lambda:datetime(2026,12,9,tzinfo=timezone.utc))
    authz.migrate(); rules(store)
    client=Mock(); client.resolve_bank_account.return_value=RECIPIENT
    with pytest.raises(DomainError): authz.resolve(client,'bob','bank','058','0000000001')
    client.resolve_bank_account.assert_not_called()
    authz.resolve(client,USER,'bank','058','0000000001')
    with pytest.raises(DomainError): authz.approve(USER,'bank','058','0000000001','Incorrect')
    with pytest.raises(DomainError): authz.enable(USER,{'bank':3000})
    authz.approve(USER,'bank','058','0000000001','Sandbox Recipient')
    authz.enable(USER,{'bank':3000})
    ledger.credit(incoming(env),'credit-event',USER)
    store.save_rule(USER,'goal-rule','goal','fixed',40000,2,True)
    assert authz.schedule()==[]
    with store.connect() as c: assert c.execute('SELECT enabled FROM hp_auto_policy').fetchone()[0]==0

def test_no_retroactive_auto_run(env):
    from paysplit.hepaid_authorizations import Authorizations
    from datetime import datetime,timezone
    store,ledger,_=env
    authz=Authorizations(ledger,clock=lambda:datetime(2026,12,11,tzinfo=timezone.utc))
    authz.migrate(); rules(store)
    client=Mock(); client.resolve_bank_account.return_value=RECIPIENT
    authz.resolve(client,USER,'bank','058','0000000001')
    authz.approve(USER,'bank','058','0000000001','Sandbox Recipient')
    ledger.credit(incoming(env),'credit-event',USER)
    authz.enable(USER,{'bank':3000})
    assert authz.schedule()==[]
