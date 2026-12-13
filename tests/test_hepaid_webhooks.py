import hashlib
import hmac
import json
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from paysplit.api import create_app
from paysplit.auth import Auth
from paysplit.store import Store
from paysplit.hepaid_webhooks import HePaidInbox, HePaidSignature, MAX_BODY
from paysplit.webhooks import WebhookError

NOW=1796925600
SECRET='whsec_fixture_only_not_a_real_secret'

def event(kind='virtual_account.credited',**updates):
    return {'id':'event-test-1','type':kind,'createdAt':'2026-12-10T12:00:00+00:00',
            'mode':'Test','data':{'synthetic':True},**updates}

def packet(value=None,*,raw=None,timestamp=NOW):
    value=event() if value is None else value
    raw=json.dumps(value).encode() if raw is None else raw
    sig=hmac.new(SECRET.encode(),str(timestamp).encode()+b'.'+raw,hashlib.sha256).hexdigest()
    return raw,(('HePaid-Signature',f't={timestamp},v1={sig}'),
                ('HePaid-Event-Id',value['id']),('HePaid-Event-Type',value['type']))

@pytest.fixture(params=['sqlite','postgres'])
def inbox(request,tmp_path):
    schema=None
    if request.param=='sqlite':
        store=Store(tmp_path/'hepaid.db')
    else:
        dsn=os.environ.get('PAY_SPLIT_TEST_DATABASE_URL')
        if not dsn: pytest.skip('PostgreSQL test DSN missing')
        import psycopg
        from psycopg import sql
        from paysplit.postgres import PostgresStore
        schema='ps_hepaid_'+uuid4().hex
        store=PostgresStore(dsn,schema)
        store.migrate()
    try:
        box=HePaidInbox(store,HePaidSignature(SECRET,clock=lambda:NOW))
        box.migrate()
        yield box
    finally:
        if schema:
            with psycopg.connect(dsn,autocommit=True) as c:
                c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

def test_duplicate_retries_are_durable_and_no_financial_effect(inbox):
    assert inbox.receive(*packet())=={'status':'accepted','state':'pending_review'}
    assert inbox.receive(*packet(timestamp=NOW+1))=={'status':'duplicate','state':'pending_review'}
    with inbox.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM hepaid_inbox').fetchone()[0]==1
        assert db.execute('SELECT COUNT(*) FROM journals').fetchone()[0]==0
        assert db.execute('SELECT COUNT(*) FROM salary_receipts').fetchone()[0]==0

def test_ping_does_not_retain_payload(inbox):
    assert inbox.receive(*packet(event('ping'))) == {'status':'accepted','state':'acknowledged'}
    with inbox.store.connect() as db:
        assert db.execute('SELECT payload FROM hepaid_inbox').fetchone()[0] is None

def test_conflicting_event_does_not_replace_original(inbox):
    inbox.receive(*packet())
    with pytest.raises(WebhookError,match='EVENT_CONFLICT'):
        inbox.receive(*packet(event(data={'synthetic':False})))
    with inbox.store.connect() as db:
        assert json.loads(db.execute('SELECT payload FROM hepaid_inbox').fetchone()[0])['data']=={'synthetic':True}

def test_concurrent_duplicates(inbox):
    with ThreadPoolExecutor(max_workers=4) as pool:
        replies=list(pool.map(lambda _:inbox.receive(*packet()),range(8)))
    assert sum(r['status']=='accepted' for r in replies)==1

def test_signature_checks():
    sig=HePaidSignature(SECRET,clock=lambda:NOW)
    raw,headers=packet()
    assert sig.verify(raw,headers).event_id=='event-test-1'
    for body,head in ((raw+b' ',headers),(raw,headers+headers[:1]),
                      packet(timestamp=NOW-301),packet(timestamp=NOW+301)):
        with pytest.raises(WebhookError,match='SIGNATURE_INVALID'): sig.verify(body,head)
    with pytest.raises(WebhookError,match='EVENT_HEADER_MISMATCH'):
        sig.verify(raw,(headers[0],('HePaid-Event-Id','other'),headers[2]))
    with pytest.raises(WebhookError,match='SANDBOX_ONLY'):
        sig.verify(*packet(event(mode='Live')))
    with pytest.raises(WebhookError,match='INVALID_PROVIDER_EVENT'):
        sig.verify(*packet(raw=b'{"id":"one","id":"two"}'))
    with pytest.raises(WebhookError,match='PAYLOAD_TOO_LARGE'):
        sig.verify(b'x'*(MAX_BODY+1),headers)

def test_optional_route_and_fixture_separation(inbox):
    store=inbox.store
    with pytest.raises(ValueError):
        create_app(store,{'x'*40:'fixture'},hepaid_inbox=inbox)
    assert TestClient(create_app(store,{'x'*40:'fixture'})).post('/v1/hepaid/webhooks').status_code==404
    class Mail:
        def send(self,*args): pass
    auth=Auth(store,Mail())
    with TestClient(create_app(store,auth=auth,hepaid_inbox=inbox)) as c:
        raw,headers=packet(event('ping'))
        assert c.post('/v1/hepaid/webhooks',content=raw,headers=dict(headers)).json()=={'status':'accepted','state':'acknowledged'}
        assert c.post('/v1/hepaid/webhooks',content=raw).status_code==401
        assert c.post('/v1/hepaid/webhooks',content=b'x'*(MAX_BODY+1)).status_code==413
