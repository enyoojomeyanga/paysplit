"""Synthetic provider responses, actual SQLite/PostgreSQL journal transactions.

These tests never contact a real payment provider or create external transfers.
"""
import os
import time
from datetime import datetime,timezone,timedelta
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from uuid import uuid4
import pytest
from paysplit.store import Store
from paysplit.domain import DomainError
from paysplit.hepaid_ledger import WalletLedger
from paysplit.hepaid_authorizations import Authorizations
from paysplit.hepaid_outbound import Outbound
from paysplit.hepaid_http import HePaidError
from paysplit.hepaid_reconciliation import Reconciliation,request_sync
from paysplit.hepaid_sync import sync_mode
from paysplit.hepaid_worker import EventWorker

SCOPE={'mode':'Test','currency':'NGN','productId':'product-1','organizationId':'org-1'}
USER='alice'
RECIPIENT={'bankCode':'058','accountNumber':'0000000001','accountName':'Sandbox Recipient'}

class Provider:
    """Stateful, explicitly synthetic test adapter."""
    def __init__(self):
        self.movements=[]
        self.payments={}
        self.transfers={}
        self.balance=0
        self.transit=0
        self.product_response=SCOPE.copy()
        self.wallet_overrides={}
        self.verify_calls=[]
        self.wallet_calls=[]
    def product(self): return self.product_response.copy()
    def wallet(self,reference):
        self.wallet_calls.append(reference)
        assert reference=='wallet-alice'
        return {**SCOPE,'id':'wallet-1','reference':reference,'status':'Active',
                'customer':{'externalId':USER},'link':None,
                'balance':{'available':self.balance,'inTransit':self.transit},**self.wallet_overrides}
    def wallet_movements(self,reference,page,page_size):
        assert reference=='wallet-alice'
        return {'items':self.movements[(page-1)*page_size:page*page_size],
                'page':page,'pageSize':page_size,'totalCount':len(self.movements)}
    def add(self,ref='deposit-1',gross=100_000,fee=1_000,payer='Recipient',paid=None):
        paid=paid or datetime.now(timezone.utc)
        net=gross-fee if payer=='Recipient' else gross
        tx={**SCOPE,'id':'provider-'+ref,'reference':ref,'status':'Succeeded',
            'paymentMethod':'BankTransfer','source':'Wallet','walletId':'wallet-1',
            'amountPaid':gross,'amountRefunded':0,'fee':fee,'feePaidBy':payer,
            'paidAt':paid.isoformat()}
        movement={'id':'movement-'+ref,'reference':ref,'type':'TopUp','fee':fee,'amount':net,
                  'createdAt':paid.isoformat(),'sender':{'accountNumber':'sensitive-placeholder'}}
        self.payments[ref]=tx
        self.movements.insert(0,movement)
        self.balance+=net
        return tx,movement
    def verify(self,ref):
        self.verify_calls.append(ref)
        result=self.payments[ref]
        if isinstance(result,Exception): raise result
        return result.copy()
    def transfer(self,ref):
        return self.transfers[ref].copy()

@pytest.fixture(params=['sqlite','postgres'])
def env(request,tmp_path):
    schema=None
    if request.param=='sqlite':
        store=Store(tmp_path/'reconcile.db')
    else:
        dsn=os.environ.get('PAY_SPLIT_TEST_DATABASE_URL')
        if not dsn: pytest.skip('PostgreSQL test DSN missing')
        import psycopg
        from psycopg import sql
        from paysplit.postgres import PostgresStore
        schema='ps_reconcile_'+uuid4().hex
        store=PostgresStore(dsn,schema);store.migrate()
    try:
        store.fixture_user(USER,True)
        store.fixture_user('bob',True)
        ledger=WalletLedger(store,reconciliation=True)
        Outbound(ledger).migrate()
        ledger.bind(USER,reference='wallet-alice',provider_id='wallet-1',product_id='product-1',organization_id='org-1')
        provider=Provider()
        def worker(**kwargs):
            return Reconciliation(ledger,provider,product_id='product-1',organization_id='org-1',
                sleep=lambda _:None,**kwargs)
        worker().migrate()
        yield store,ledger,provider,worker
    finally:
        if schema:
            with psycopg.connect(dsn,autocommit=True) as c:
                c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

def count(store,table):
    with store.connect() as c: return c.execute('SELECT count(*) FROM '+table).fetchone()[0]

def checkpoint(store):
    with store.connect() as c: return dict(c.execute('SELECT * FROM hp_poll_checkpoint WHERE user_id=?',(USER,)).fetchone())

def receipt(store):
    with store.connect() as c: return c.execute('SELECT id FROM hp_credit ORDER BY paid_at LIMIT 1').fetchone()[0]

def test_topup_dedup_and_no_fake_webhook(env):
    store,ledger,provider,worker=env
    provider.add()
    assert worker().run()['ready']==1
    assert worker().run()['ready']==1
    assert provider.verify_calls==['deposit-1']
    assert count(store,'hp_credit')==1
    assert count(store,'hp_api_evidence')==1
    assert count(store,'hepaid_inbox')==0
    assert count(store,'hp_applied_event')==0
    assert checkpoint(store)['state']=='ready'
    with store.connect() as c:
        evidence=c.execute('SELECT evidence FROM hp_api_evidence').fetchone()[0]
        assert 'sensitive-placeholder' not in evidence
        assert store._balance(c,'salary:'+USER)==99_000
    assert not ledger.verify()

def test_organization_fee(env):
    store,ledger,provider,worker=env
    provider.add(payer='Organization')
    assert worker().run()['ready']==1
    with store.connect() as c:
        row=c.execute('SELECT gross,net,organization_fee FROM hp_credit').fetchone()
        assert tuple(row[k] for k in ('gross','net','organization_fee'))==(100_000,100_000,1_000)
    assert not ledger.verify()

@pytest.mark.parametrize('field,value',[
    ('status','Pending'),('currency','USD'),('mode','Live'),('walletId','wrong'),
    ('organizationId','wrong'),('productId','wrong'),('source','Checkout'),
    ('source',None),('paymentMethod','Card'),('amountPaid',99_999),('amountRefunded',1),
    ('feePaidBy',None),('reference','other')])
def test_bad_transaction_never_posts(env,field,value):
    store,ledger,provider,worker=env
    tx,_=provider.add();tx[field]=value
    assert worker().run()['ready']==0
    assert count(store,'hp_credit')==0
    assert checkpoint(store)['state']=='review'
    assert not ledger.verify()

@pytest.mark.parametrize('override',[{'customer':{'externalId':'bob'}},{'link':{'status':'Active'}},
    {'status':'Closed'},{'id':'other-wallet'}])
def test_wallet_owner_or_authority_mismatch(env,override):
    store,_,provider,worker=env
    provider.add();provider.wallet_overrides=override
    assert worker().run()['ready']==0
    assert provider.verify_calls==[]
    assert count(store,'hp_credit')==0

def test_product_scope_blocks_before_wallet_read(env):
    store,_,provider,worker=env
    provider.product_response['organizationId']='wrong'
    assert worker().run()['status']=='provider_unavailable'
    assert provider.wallet_calls==[]
    assert count(store,'hp_credit')==0

def test_full_pagination_restart_and_insert_at_head(env):
    store,ledger,provider,worker=env
    provider.add('old');provider.add('new')
    assert worker(page_size=1).run()['ready']==0
    assert checkpoint(store)['next_page']==2
    with pytest.raises(DomainError,match='RECONCILIATION_REQUIRED'):
        ledger.preview(USER,receipt(store),{})
    # Insert after the first page was committed; restart safely at page one.
    provider.add('newest')
    assert worker(page_size=1).run()['ready']==0
    assert checkpoint(store)['next_page']==2
    assert worker(page_size=1).run()['ready']==0
    assert worker(page_size=1).run()['ready']==1
    assert count(store,'hp_credit')==3
    assert sorted(provider.verify_calls)==['new','newest','old']
    assert not ledger.verify()

def test_timeout_recovers_candidate_without_double_post(env):
    store,ledger,provider,worker=env
    tx,_=provider.add()
    provider.payments['deposit-1']=HePaidError('transport_outcome_unknown')
    assert worker().run()['ready']==0
    assert checkpoint(store)['state']=='retry'
    assert count(store,'hp_reconciliation_candidate')==1
    assert count(store,'hp_credit')==0
    provider.payments['deposit-1']=tx
    # Simulate expiry of retry timer without sleeps.
    with store.tx() as c:c.execute('UPDATE hp_poll_checkpoint SET due_at=0')
    assert worker().run()['ready']==1
    assert count(store,'hp_credit')==1
    assert not ledger.verify()

def test_balance_mismatch_holds_allocation(env):
    store,ledger,provider,worker=env
    provider.add();provider.balance-=1
    assert worker().run()['ready']==0
    assert count(store,'hp_credit')==1  # verified receipt, not available to split
    with pytest.raises(DomainError,match='RECONCILIATION_REQUIRED'):
        ledger.preview(USER,receipt(store),{})
    provider.balance+=1
    with store.tx() as c:c.execute('UPDATE hp_poll_checkpoint SET due_at=0')
    assert worker().run()['ready']==1
    assert count(store,'hp_credit')==1

def test_nonsalary_movement_cannot_create_credit(env):
    store,_,provider,worker=env
    _,movement=provider.add();movement['type']='WalletCredit'
    assert worker().run()['ready']==0
    assert count(store,'hp_credit')==0
    assert provider.verify_calls==[]

def test_conflicting_repeated_movement_holds_account(env):
    store,ledger,provider,worker=env
    _,movement=provider.add()
    assert worker().run()['ready']==1
    movement['amount']+=1
    assert worker().run()['ready']==0
    assert count(store,'hp_credit')==1
    assert not ledger.verify()

def test_auto_allocation_after_reconciliation_only_and_no_replay(env):
    store,ledger,provider,worker=env
    store.add_destination(USER,'goal','wallet')
    store.save_rule(USER,'r1','goal','fixed',50_000,1,True)
    # Existing consent predates the new confirmed transaction.
    policy=Authorizations(ledger,clock=lambda:datetime.now(timezone.utc)-timedelta(seconds=20))
    policy.enable(USER,{})
    provider.add()
    assert worker().run()['ready']==1
    runs=policy.schedule()
    assert len(runs)==1
    assert ledger.report(USER,runs[0])['balances']['wallet:goal']==50_000
    assert worker().run()['ready']==1
    assert policy.schedule()==[]
    assert count(store,'hp_run')==1
    assert not ledger.verify()

def test_historical_receipt_not_auto_split(env):
    store,ledger,provider,worker=env
    store.add_destination(USER,'goal','wallet')
    store.save_rule(USER,'r1','goal','fixed',50_000,1,True)
    policy=Authorizations(ledger,clock=lambda:datetime.now(timezone.utc)-timedelta(days=2))
    policy.enable(USER,{})
    provider.add(paid=datetime.now(timezone.utc)-timedelta(days=1))
    assert worker().run()['ready']==1
    assert policy.schedule()==[]
    assert count(store,'hp_credit')==1
    assert count(store,'hp_run')==0

def test_stale_checkpoint_blocks_manual_preview(env):
    store,ledger,provider,worker=env
    provider.add();assert worker().run()['ready']==1
    with store.tx() as c:c.execute('UPDATE hp_poll_checkpoint SET last_success=?',(int(time.time())-901,))
    with pytest.raises(DomainError,match='RECONCILIATION_REQUIRED'):
        ledger.preview(USER,receipt(store),{})

def test_global_lease_and_concurrent_workers(env):
    store,ledger,provider,worker=env
    provider.add()
    first=worker();assert first._claim()
    assert worker().run()['status']=='busy'
    # Simulate crashed worker lease expiry; another may resume.
    with store.tx() as c:c.execute('UPDATE hp_poll_control SET lease_until=0')
    assert worker().run()['ready']==1
    assert count(store,'hp_credit')==1
    assert count(store,'hp_reconciliation_run')==2
    assert not ledger.verify()

def test_budget_continues_from_persisted_candidates(env):
    store,ledger,provider,worker=env
    provider.add('one');provider.add('two')
    assert worker(request_limit=5).run()['status']=='incomplete'
    assert checkpoint(store)['state']=='scanning'
    assert worker(request_limit=5).run()['ready']==1
    assert count(store,'hp_credit')==2
    assert len(provider.verify_calls)==2

def test_transfer_reconcile_pending_success_reversal(env):
    store,ledger,provider,worker=env
    provider.add();assert worker().run()['ready']==1
    store.add_destination(USER,'bank','beneficiary')
    store.save_rule(USER,'bankrule','bank','fixed',30_000,1,True)
    run=ledger.start(USER,receipt(store),{'bank':2000})
    aid=ledger.report(USER,run)['allocations'][0]['id']
    ref=ledger.bind_intent(USER,aid,RECIPIENT)
    # Simulate a pre-existing independently initiated test transfer. Never create
    # one through the worker. Set the known intent into uncertain state.
    with store.tx() as c:c.execute("INSERT INTO hp_outbound VALUES (?,'uncertain',NULL,NULL,NULL)",(aid,))
    provider.transfers[ref]={**SCOPE,'id':'tx-'+ref,'reference':ref,'status':'Pending',
        'sourceWallet':'wallet-alice','recipient':RECIPIENT,'amount':30_000,'fee':1000}
    provider.transit=31_000;provider.balance-=31_000
    provider.movements.insert(0,{'id':'withdraw-1','type':'Withdrawal','reference':ref,'amount':-31_000})
    assert worker().run()['ready']==1
    assert ledger.report(USER,run)['allocations'][0]['status']=='reserved'
    with store.tx() as c:c.execute('UPDATE hp_transfer_poll SET checked_at=0')
    provider.transfers[ref]['status']='Succeeded';provider.transit=0
    assert worker().run()['ready']==1
    assert ledger.report(USER,run)['allocations'][0]['status']=='successful'
    with store.tx() as c:c.execute('UPDATE hp_transfer_poll SET checked_at=0')
    provider.transfers[ref]['status']='Reversed';provider.balance+=30_000
    provider.movements.insert(0,{'id':'reverse-1','type':'WithdrawalReversed','reference':ref,'amount':30_000})
    assert worker().run()['ready']==1
    assert ledger.report(USER,run)['allocations'][0]['status']=='reversed'
    assert count(store,'hp_api_evidence')==4
    assert count(store,'hepaid_inbox')==0
    assert not ledger.verify()

def test_reconciliation_cannot_run_signed_worker(env):
    _,ledger,provider,_=env
    with pytest.raises(ValueError):EventWorker(ledger,provider)

def test_configuration_mode(monkeypatch):
    from paysplit.sandbox import REQUIRED,check_configuration
    for key in REQUIRED:monkeypatch.setenv(key,'test-placeholder')
    for key in ('PAYSPLIT_DEV_TOKENS','PAYSPLIT_LOCAL_ONLY','HEPAID_WEBHOOK_SECRET'):monkeypatch.delenv(key,raising=False)
    for key,value in {'PAYSPLIT_AUTH_MODE':'smtp','PAYSPLIT_WALLET_SANDBOX':'1',
        'HEPAID_TEST_SECRET_KEY':'hp_test_sk_fixture','SMTP_PORT':'2525','SMTP_TLS_MODE':'starttls',
        'HEPAID_SYNC_MODE':'reconciliation'}.items():monkeypatch.setenv(key,value)
    check_configuration()
    monkeypatch.setenv('HEPAID_SYNC_MODE','webhook')
    with pytest.raises(ValueError,match='HEPAID_WEBHOOK_SECRET'):check_configuration()
    monkeypatch.setenv('HEPAID_SYNC_MODE','typo')
    with pytest.raises(ValueError):check_configuration()

def test_reconciliation_app_no_webhook_and_admin_only(env):
    from paysplit.auth import Auth,password_hash
    from paysplit.api import create_app
    from paysplit.onboarding import Onboarding
    from paysplit.provisioning import Provisioning
    from fastapi.testclient import TestClient
    store,ledger,provider,worker=env
    auth=Auth(store,Mock());auth.migrate()
    with store.tx() as c:
        c.execute("""INSERT INTO auth_identities(id,email,first_name,last_name,password_hash,role,verified_at)
            VALUES (?,?,?,?,?,'customer',1)""",(USER,'alice@example.com','Alice','Test',password_hash('fixture password long')))
    admin=auth.provision_admin('admin@example.com','Admin','Test','long fixture password')
    with store.tx() as c:c.execute('UPDATE auth_identities SET verified_at=1 WHERE id=?',(admin,))
    onboarding=Onboarding(store,Mock())
    provision=Provisioning(onboarding,ledger,provider,product_id='product-1',organization_id='org-1')
    with TestClient(create_app(store,auth=auth,wallet_ledger=ledger,onboarding=onboarding,provisioning=provision)) as api:
        assert api.get('/health').json()['sync_mode']=='reconciliation'
        assert api.post('/v1/hepaid/webhooks',json={}).status_code==404
        url='/v1/admin/wallet-ledger/reconciliation'
        assert api.get(url).status_code==401
        customer=auth.login('alice@example.com','fixture password long','peer')['access_token']
        headers={'Authorization':'Bearer '+customer}
        assert api.post(url+'/alice',headers=headers).status_code in (401,403)
        admin_token=auth.login('admin@example.com','long fixture password','peer')['access_token']
        headers={'Authorization':'Bearer '+admin_token}
        assert api.post(url+'/alice',headers=headers).json()=={'status':'queued'}
        assert api.post(url+'/alice',headers=headers).json()=={'status':'already_queued'}
        assert api.get(url,headers=headers).json()['wallets'][0]['user_id']==USER
    assert provider.wallet_calls==[]
    assert count(store,'hp_credit')==0

def test_preflight_reconciliation_scope(monkeypatch):
    from paysplit import preflight
    for key in ('PAYSPLIT_LOCAL_ONLY','PAYSPLIT_DEV_TOKENS','HEPAID_WEBHOOK_SECRET','PAYSPLIT_ALLOWED_EMAILS'):
        monkeypatch.delenv(key,raising=False)
    for key,value in {'PAYSPLIT_AUTH_MODE':'smtp','PAYSPLIT_WALLET_SANDBOX':'1','HEPAID_SYNC_MODE':'reconciliation',
        'DATABASE_URL':'postgresql://example@db.example.com/test?sslmode=verify-full',
        'SMTP_HOST':'smtp.example.com','SMTP_PORT':'2525','SMTP_USERNAME':'example@example.com',
        'SMTP_PASSWORD':'fixture-only-password','SMTP_FROM':'example@example.com','SMTP_TLS_MODE':'starttls',
        'HEPAID_TEST_SECRET_KEY':'hp_test_sk_fixture','HEPAID_PRODUCT_ID':'product-1','HEPAID_ORGANIZATION_ID':'org-1',
        'DOJAH_SANDBOX_APP_ID':'test_app','DOJAH_SANDBOX_SECRET_KEY':'fixture-secret','DOJAH_SANDBOX_WIDGET_ID':'test_widget'}.items():
        monkeypatch.setenv(key,value)
    client=Provider()
    monkeypatch.setattr(preflight,'hepaid_config',lambda:client)
    result=preflight.report(hepaid=True)
    assert result['webhook']['status']=='NOT_REQUIRED_API_RECONCILIATION'
    assert result['hepaid']['status']=='TEST_PRODUCT_SCOPE_VERIFIED'
    client.product_response['mode']='Live'
    assert preflight.report(hepaid=True)['hepaid']['status']=='PROBE_FAILED'

def test_signed_and_direct_evidence_dedup(env):
    # A previously signed credit must not be posted twice after mode migration.
    from test_hepaid_ledger import signed,SECRET,NOW
    from paysplit.hepaid_webhooks import HePaidInbox,HePaidSignature
    store,ledger,provider,worker=env
    tx,_=provider.add()
    signed_ledger=WalletLedger(store)
    inbox=HePaidInbox(store,HePaidSignature(SECRET,clock=lambda:NOW))
    signed(inbox,'signed-prior','wallet.credited',{'transaction':tx,'wallet':provider.wallet('wallet-alice')})
    first=signed_ledger.credit(provider,'signed-prior',USER)
    assert worker().run()['ready']==1
    assert receipt(store)==first
    assert count(store,'hp_credit')==1
    assert count(store,'hp_api_evidence')==1
    assert not ledger.verify()


def test_unexplained_in_transit_cannot_be_available(env):
    store,ledger,provider,worker=env
    provider.add();provider.balance-=1;provider.transit=1
    assert worker().run()['ready']==0
    assert checkpoint(store)['reason']=='WALLET_BALANCE_MISMATCH'
    with pytest.raises(DomainError,match='RECONCILIATION_REQUIRED'):
        ledger.preview(USER,receipt(store),{})

def test_failed_transfer_restores_reservation(env):
    store,ledger,provider,worker=env
    provider.add();assert worker().run()['ready']==1
    store.add_destination(USER,'bank','beneficiary')
    store.save_rule(USER,'bankrule','bank','fixed',30_000,1,True)
    run=ledger.start(USER,receipt(store),{'bank':2000})
    aid=ledger.report(USER,run)['allocations'][0]['id']
    ref=ledger.bind_intent(USER,aid,RECIPIENT)
    with store.tx() as c:c.execute("INSERT INTO hp_outbound VALUES (?,'uncertain',NULL,NULL,NULL)",(aid,))
    provider.transfers[ref]={**SCOPE,'id':'tx-'+ref,'reference':ref,'status':'Failed',
        'sourceWallet':'wallet-alice','recipient':RECIPIENT,'amount':30_000,'fee':1000}
    provider.movements.insert(0,{'id':'withdraw-1','type':'Withdrawal','reference':ref,'amount':-31_000})
    provider.movements.insert(0,{'id':'returned-1','type':'WithdrawalReturned','reference':ref,'amount':31_000})
    assert worker().run()['ready']==1
    report=ledger.report(USER,run)
    assert report['allocations'][0]['status']=='failed'
    assert report['balances']['salary:alice']==99_000
    assert report['balances']['reserved:alice']==0
    assert not ledger.verify()

def test_unknown_or_excess_transfer_fee_preserves_reserve(env):
    store,ledger,provider,worker=env
    provider.add();assert worker().run()['ready']==1
    store.add_destination(USER,'bank','beneficiary')
    store.save_rule(USER,'bankrule','bank','fixed',30_000,1,True)
    run=ledger.start(USER,receipt(store),{'bank':500})
    aid=ledger.report(USER,run)['allocations'][0]['id']
    ref=ledger.bind_intent(USER,aid,RECIPIENT)
    with store.tx() as c:c.execute("INSERT INTO hp_outbound VALUES (?,'uncertain',NULL,NULL,NULL)",(aid,))
    provider.transfers[ref]={**SCOPE,'id':'tx-'+ref,'reference':ref,'status':'Succeeded',
        'sourceWallet':'wallet-alice','recipient':RECIPIENT,'amount':30_000,'fee':1000}
    assert worker().run()['ready']==0
    assert ledger.report(USER,run)['allocations'][0]['status']=='reserved'
    assert ledger.report(USER,run)['balances']['reserved:alice']==30_500
    assert not ledger.verify()
