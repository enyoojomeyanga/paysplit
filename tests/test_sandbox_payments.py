"""Contract tests only: no HePaid endpoint or sandbox credentials."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from paysplit.store import Store
from paysplit.api import create_app
from paysplit.auth import Auth
from paysplit.administration import provision_admin
from paysplit.sandbox_payments import SandboxPayments, PaymentError
from paysplit.webhooks import LocalWebhook, WebhookError
from paysplit.automation import Automation
from paysplit.domain import DomainError

NOW=1796925600

class Gateway:
    sandbox=True
    def __init__(self):
        self.calls=[]
        self.error=False
        self.override=None
    def authenticate_event(self,body,headers):
        if headers!=(('test-signature','valid'),):
            raise WebhookError(401,'SIGNATURE_INVALID')
        return json.loads(body)
    def fetch_event_truth(self,event):
        if self.error: raise TimeoutError()
        return self.override if self.override is not None else event
    def start_test_payin(self,collection_reference,amount_minor,idempotency_key):
        self.calls.append((collection_reference,amount_minor,idempotency_key))
        if self.error: raise TimeoutError()
        return 'test-'+idempotency_key

@pytest.fixture(params=['sqlite','postgres'])
def env(request,tmp_path):
    schema=None
    if request.param=='sqlite':
        s=Store(tmp_path/'payments.db')
    else:
        dsn=os.environ.get('PAY_SPLIT_TEST_DATABASE_URL')
        if not dsn: pytest.skip('PostgreSQL test DSN missing')
        import psycopg
        from psycopg import sql
        from paysplit.postgres import PostgresStore
        schema='ps_pay_'+uuid4().hex
        s=PostgresStore(dsn,schema)
        s.migrate()
    try:
        s.fixture_user('alice',True)
        s.fixture_user('bob',False)
        provision_admin(s,'operator')
        # Trusted test setup only. Real provisioning must come from vendor.
        LocalWebhook(s,b'x'*32).bind_collection('alice','acct-a')
        g=Gateway()
        p=SandboxPayments(s,g,clock=lambda:NOW)
        p.migrate()
        yield s,g,p
    finally:
        if schema:
            with psycopg.connect(dsn,autocommit=True) as c:
                c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

def event(event_id='evt1',**changes):
    return {'event_id':event_id,'event_type':'salary.confirmed','data':{
        'reference':'salary-a','collection_reference':'acct-a','amount_minor':10000,
        'currency':'NGN','status':'confirmed','confirmed_at':'2026-12-09T23:30:00Z',**changes}}

def send(p,e=None,headers=(('test-signature','valid'),)):
    return p.receive(json.dumps(e if e is not None else event()).encode(),headers)

def count(s,table):
    with s.connect() as c: return c.execute('SELECT count(*) FROM '+table).fetchone()[0]

def test_payin_does_not_credit_until_verified_event(env):
    s,g,p=env
    row=p.initiate('operator','alice','key1',10000)
    assert row['state']=='submitted'
    assert count(s,'salary_receipts')==0
    assert p.initiate('operator','alice','key1',10000)==row
    assert len(g.calls)==1
    assert send(p)['effect']=='receipt_posted'
    assert send(p)['status']=='duplicate'
    assert send(p,event('evt2'))['effect']=='receipt_already_posted'
    assert count(s,'salary_receipts')==1 and not s.verify()

def test_signature_and_authoritative_mismatch(env):
    s,g,p=env
    with pytest.raises(WebhookError) as e: send(p,headers=())
    assert e.value.status==401
    g.override=event(amount_minor=20000)
    with pytest.raises(WebhookError) as e: send(p)
    assert e.value.status==409
    g.override=None
    g.error=True
    with pytest.raises(WebhookError) as e: send(p)
    assert e.value.status==503
    assert count(s,'salary_receipts')==0 and count(s,'webhook_events')==0

def test_unknown_outcome_not_resent(env):
    s,g,p=env
    g.error=True
    row=p.initiate('operator','alice','key1',10000)
    assert row['state']=='unknown'
    g.error=False
    assert p.initiate('operator','alice','key1',10000)==row
    assert len(g.calls)==1 and count(s,'salary_receipts')==0

def test_eligibility_admin_and_conflict(env):
    s,g,p=env
    with pytest.raises(DomainError): p.initiate('operator','bob','key1',10000)
    with pytest.raises(PaymentError): p.initiate('alice','alice','key1',10000)
    with pytest.raises(PaymentError): p.get('alice','key1')
    p.initiate('operator','alice','key1',10000)
    with pytest.raises(PaymentError) as e: p.initiate('operator','alice','key1',20000)
    assert e.value.status==409 and len(g.calls)==1

def test_concurrent_requests_single_provider_call(env):
    s,g,p=env
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows=list(pool.map(lambda _:p.initiate('operator','alice','same',10000),range(8)))
    assert {r['id'] for r in rows}=={'same'}
    assert len(g.calls)==1 and count(s,'salary_receipts')==0

def test_gate_and_webhook_route(env):
    s,g,p=env
    with pytest.raises(ValueError): create_app(s,{'a'*40:'alice'},payments=p)
    assert TestClient(create_app(s,{'a'*40:'alice'})).post('/v1/provider/webhooks').status_code==404
    class Mail:
        def send(self,*args): pass
    auth=Auth(s,Mail(),clock=lambda:NOW)
    c=TestClient(create_app(s,auth=auth,payments=p))
    assert c.post('/v1/admin/sandbox-payins',json={'user_id':'alice','idempotency_key':'key1','amount_minor':10000}).status_code==401
    assert c.post('/v1/provider/webhooks',json=event(),headers={'test-signature':'bad'}).status_code==401

def test_non_sandbox_rejected(env):
    s,g,p=env
    g.sandbox=False
    with pytest.raises(ValueError): SandboxPayments(s,g)
