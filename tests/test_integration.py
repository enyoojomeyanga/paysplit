import json
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient
from paysplit.store import Store
from paysplit.api import create_app
from paysplit.automation import Automation
from paysplit.webhooks import LocalWebhook, sign, MAX_BODY
from paysplit.providers import VerificationResult
from paysplit.reconciliation import Statement, StatementRecord, reconcile

NOW=1796925600 # fixed test clock, 2026-12-10 UTC
SECRET=b'x'*32
@pytest.fixture
def env(tmp_path):
    s=Store(tmp_path/'i.db'); s.fixture_user('alice',True); s.fixture_user('bob',False)
    s.add_destination('alice','bank','beneficiary'); s.save_rule('alice','rule','bank','fixed',6000,1,True)
    h=LocalWebhook(s,SECRET,clock=lambda:NOW); h.bind_collection('alice','acct-a'); h.bind_recipient('alice','bank','recipient-a')
    return s,h,TestClient(create_app(s,{'a'*40:'alice'},webhook=h))

def salary(event='evt1',**updates):
    return {'event_id':event,'event_type':'salary.confirmed','data':{'reference':'salary-a','collection_reference':'acct-a','amount_minor':10000,'currency':'NGN','status':'confirmed','confirmed_at':'2026-12-09T23:30:00Z',**updates}}
def send(c,event=None,*,body=None,timestamp=str(NOW),signature=None):
    body=json.dumps(event).encode() if body is None else body
    return c.post('/v1/local/webhooks',content=body,headers={'x-local-timestamp':timestamp,'x-local-signature':sign(SECRET,timestamp,body) if signature is None else signature})
def count(s,table):
    with s.connect() as c: return c.execute('SELECT count(*) FROM '+table).fetchone()[0]
def payout(job,event='pay1',**updates):
    return {'event_id':event,'event_type':'payout.updated','data':{'idempotency_key':job.key,'recipient_reference':'recipient-a','reference':'transfer-a','amount_minor':6000,'currency':'NGN','status':'settled',**updates}}
def setup_job(env):
    s,h,c=env; assert send(c,salary()).status_code==200
    a=Automation(s,clock=lambda:NOW); run=a.schedule()[0]; job=a.claim(); return a,run,job

def test_disabled_by_default(env):
    s,_,_=env; c=TestClient(create_app(s,{'a'*40:'alice'})); assert send(c,salary()).status_code==404
@pytest.mark.parametrize('kwargs',[{'signature':'0'*64},{'timestamp':str(NOW-301)},{'timestamp':str(NOW+301)},{'signature':'bad'}])
def test_bad_signature(env,kwargs):
    s,h,c=env; assert send(c,salary(),**kwargs).status_code==401; assert count(s,'salary_receipts')==0

def test_tamper_raw_body(env):
    s,h,c=env; raw=json.dumps(salary()).encode(); sig=sign(SECRET,str(NOW),raw)
    assert send(c,body=raw+b' ',signature=sig).status_code==401

def test_payload_bound(env):
    s,h,c=env; assert send(c,body=b'x'*(MAX_BODY+1)).status_code==413
@pytest.mark.parametrize('raw',[b'{',b'{"event_id":"a","event_id":"b"}',b'NaN',b'\xff'])
def test_malformed(env,raw):
    s,h,c=env; assert send(c,body=raw).status_code==400
@pytest.mark.parametrize('changes',[{'amount_minor':True},{'amount_minor':1.2},{'currency':'USD'},{'status':'pending'},{'extra':True},{'confirmed_at':'2026-02-31T00:00:00Z'}])
def test_invalid_schema(env,changes):
    s,h,c=env; assert send(c,salary(**changes)).status_code==422; assert count(s,'webhook_events')==0

def test_duplicate_and_conflict(env):
    s,h,c=env; assert send(c,salary()).json()['effect']=='receipt_posted'
    assert send(c,salary()).json()['status']=='duplicate'
    assert send(c,salary('evt2')).json()['effect']=='receipt_already_posted'
    assert send(c,salary(amount_minor=1)).status_code==409
    assert send(c,salary('evt3',amount_minor=1)).status_code==409
    assert count(s,'salary_receipts')==1 and count(s,'journals')==1 and not s.verify()

def test_concurrent_event(env):
    s,h,c=env
    raw=json.dumps(salary()).encode(); sig=sign(SECRET,str(NOW),raw)
    with ThreadPoolExecutor(max_workers=8) as ex:
        r=list(ex.map(lambda _:h.ingest(raw,str(NOW),sig),range(16)))
    assert sum(x['status']=='accepted' for x in r)==1 and count(s,'journals')==1

def test_unbound_collection(env):
    s,h,c=env; assert send(c,salary(collection_reference='unknown')).status_code==409; assert count(s,'salary_receipts')==0

def test_revoked_credit_preserved_but_not_disbursed(env):
    s,h,c=env; s.fixture_eligibility('alice',False); assert send(c,salary()).status_code==200
    assert not Automation(s).schedule() and count(s,'journals')==1

def test_atomic_rollback(env):
    s,h,c=env
    with s.tx() as db: db.execute("CREATE TRIGGER fail_event BEFORE INSERT ON webhook_events BEGIN SELECT RAISE(ABORT,'test'); END")
    assert send(c,salary()).status_code==409; assert count(s,'journals')==0 and count(s,'provider_receipts')==0

def test_payout_settlement_and_stale_pending(env):
    s,h,c=env; a,run,job=setup_job(env)
    assert send(c,payout(job)).json()['effect']=='outcome_posted'
    assert send(c,payout(job)).json()['status']=='duplicate'
    assert send(c,payout(job,'pay2',status='pending')).json()['effect']=='stale_pending_ignored'
    assert send(c,payout(job,'pay3',status='failed')).status_code==409
    assert s.report('alice',run)['status']=='successful'; assert not a.verify()
@pytest.mark.parametrize('changes',[{'recipient_reference':'wrong'},{'amount_minor':1},{'idempotency_key':'unknown'}])
def test_payout_mismatch(env,changes):
    s,h,c=env; a,run,job=setup_job(env); assert send(c,payout(job,**changes)).status_code==409
    assert s.report('alice',run)['balances']['reserved:alice']==6000

def test_payout_pending_then_failed(env):
    s,h,c=env; a,run,job=setup_job(env)
    assert send(c,payout(job,status='pending')).json()['effect']=='verification_required'
    assert send(c,payout(job,'pay2',status='failed')).status_code==200
    assert s.report('alice',run)['balances']['salary:alice']==10000; assert not a.verify()

def test_payout_unsolicited(env):
    s,h,c=env; assert send(c,salary()).status_code==200; a=Automation(s); a.schedule()
    with s.connect() as db: key=db.execute('SELECT idempotency_key FROM payout_jobs').fetchone()[0]
    from types import SimpleNamespace
    assert send(c,payout(SimpleNamespace(key=key))).json()['error']['code']=='PAYOUT_NOT_DISPATCHED'

def test_kyc_requires_both():
    assert VerificationResult('r','approved','pending').status=='pending'
    assert VerificationResult('r','approved','approved').status=='approved'
    assert VerificationResult('r','approved','rejected').status=='rejected'
    assert VerificationResult('r','action_required','approved').status=='action_required'

def test_reconciliation(env):
    s,h,c=env; a,run,job=setup_job(env); assert send(c,payout(job)).status_code==200
    salary_record=StatementRecord('salary','salary-a','acct-a',10000,'NGN','confirmed')
    payout_record=StatementRecord('payout','transfer-a','recipient-a',6000,'NGN','settled',job.key)
    assert reconcile(s,Statement((salary_record,payout_record),True))['status']=='matched'
    assert reconcile(s,Statement((salary_record,),False))['status']=='incomplete'
    assert reconcile(s,Statement((salary_record,),True))['issues'][0]['code']=='MISSING_EXTERNAL'
    bad=StatementRecord('payout','transfer-a','recipient-a',6001,'NGN','settled',job.key)
    assert reconcile(s,Statement((salary_record,bad),True))['issues'][0]['code']=='DETAIL_MISMATCH'
    assert reconcile(s,Statement((salary_record,salary_record,payout_record),True))['issues'][0]['code']=='DUPLICATE_EXTERNAL_RECORD'
    extra=StatementRecord('salary','extra','acct-a',1,'NGN','confirmed')
    assert reconcile(s,Statement((salary_record,payout_record,extra),True))['issues'][0]['code']=='MISSING_INTERNAL'
    assert not a.verify()

def test_missing_or_duplicate_headers(env):
    s,h,c=env; raw=json.dumps(salary()).encode(); sig=sign(SECRET,str(NOW),raw)
    assert c.post('/v1/local/webhooks',content=raw).status_code==401
    assert c.post('/v1/local/webhooks',content=raw,headers=[('x-local-timestamp',str(NOW)),('x-local-signature',sig),('x-local-signature',sig)]).status_code==401
    assert count(s,'journals')==0

def test_pending_reconciliation_and_legacy_visibility(env):
    s,h,c=env; assert send(c,salary()).status_code==200
    Automation(s).schedule()
    r=StatementRecord('salary','salary-a','acct-a',10000,'NGN','confirmed')
    result=reconcile(s,Statement((r,),True)); assert result['status']=='incomplete' and result['pending']==1
    s.fixture_user('legacy',True); s.fixture_confirm_salary('legacy','old','2026-12',100)
    result=reconcile(s,Statement((r,),True)); assert result['untracked_local_records']==1 and result['status']=='incomplete'

def test_cycle_from_provider_confirmation(env):
    s,h,c=env; assert send(c,salary(confirmed_at='2026-11-30T23:30:00Z')).status_code==200
    with s.connect() as db: assert db.execute('SELECT cycle FROM salary_receipts').fetchone()[0]=='2026-12'
