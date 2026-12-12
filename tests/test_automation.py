from concurrent.futures import ThreadPoolExecutor
import sqlite3
import pytest
from paysplit.store import Store
from paysplit.domain import DomainError
from paysplit.automation import Automation, LocalFixtureProvider, Outcome

class Clock:
    def __init__(self): self.now=1000
    def __call__(self): return self.now
    def advance(self,n): self.now+=n

@pytest.fixture
def setup(tmp_path):
    s=Store(tmp_path/'test.db'); s.fixture_user('alice',True)
    s.add_destination('alice','bank','beneficiary'); s.save_rule('alice','r-bank','bank','fixed',60,1,True)
    s.add_destination('alice','wallet','wallet'); s.save_rule('alice','r-wallet','wallet','fixed',30,2,True)
    clock=Clock(); a=Automation(s,clock=clock,lease_seconds=10,max_attempts=3)
    return s,a,clock

def receipt(s): return s.fixture_confirm_salary('alice','salary1','2026-12',100)
def start(s,a): receipt(s); return a.schedule()[0]
def queue(s):
    with s.connect() as c: return dict(c.execute('SELECT * FROM dispatch_queue').fetchone())

def test_no_salary_no_trigger(setup):
    s,a,_=setup; assert a.schedule()==[]; assert a.claim() is None

def test_scheduler_automatic_and_repeat(setup):
    s,a,_=setup; r=start(s,a); assert a.schedule()==[]
    assert s.report('alice',r)['trigger']=='automatic'; assert queue(s)['state']=='ready'; assert not a.verify()

def test_concurrent_scheduler_manual(setup):
    s,a,_=setup; receipt(s)
    with ThreadPoolExecutor(max_workers=8) as ex:
        results=list(ex.map(lambda i: a.schedule() if i%2 else [s.start_run('alice','salary1','manual')],range(16)))
    assert len({r for rs in results for r in rs})==1
    with s.connect() as c: assert c.execute('SELECT count(*) FROM dispatch_queue').fetchone()[0]==1
    assert not a.verify()

def test_concurrent_claim(setup):
    s,a,_=setup; start(s,a)
    with ThreadPoolExecutor(max_workers=8) as ex: jobs=list(ex.map(lambda _:a.claim(),range(16)))
    assert len([j for j in jobs if j])==1
    assert queue(s)['attempts']==1

def test_atomic_outbox_rollback(setup):
    s,a,_=setup; receipt(s)
    with s.tx() as c: c.execute("CREATE TRIGGER break_queue BEFORE INSERT ON dispatch_queue BEGIN SELECT RAISE(ABORT,'test fault'); END;")
    with pytest.raises(sqlite3.IntegrityError): a.schedule()
    with s.connect() as c:
        for table in ('runs','allocations','payout_jobs','dispatch_queue'):
            assert c.execute('SELECT count(*) FROM '+table).fetchone()[0]==0
    assert not a.verify()

def test_success_and_next_priority(setup):
    s,a,_=setup; r=start(s,a); p=LocalFixtureProvider(s)
    assert a.work_once(p); assert not a.work_once(p)
    report=s.report('alice',r)
    assert report['status']=='successful' and report['balances']=={'salary:alice':10,'reserved:alice':0,'wallet:wallet':30}
    assert queue(s)['state']=='done'; assert not a.verify()

def test_definitive_failure_releases(setup):
    s,a,_=setup; r=start(s,a); j=a.claim(); assert a.finish(j,Outcome('failed'))
    assert s.report('alice',r)['balances']=={'salary:alice':70,'reserved:alice':0,'wallet:wallet':30}
    assert not a.verify()

def test_crash_after_remote_effect(setup):
    s,a,clock=setup; r=start(s,a); p=LocalFixtureProvider(s); j=a.claim(); p.dispatch(j)
    clock.advance(10); reopened=Store(s.path); b=Automation(reopened,clock=clock,lease_seconds=10,max_attempts=3)
    recovery=b.claim(); assert recovery.mode=='verify' and recovery.key==j.key
    assert not a.finish(j,Outcome('failed'))
    assert b.finish(recovery,LocalFixtureProvider(reopened).verify(recovery))
    assert s.report('alice',r)['status']=='successful'; assert not b.verify()
    with s.connect() as c:
        assert c.execute('SELECT count(*) FROM local_provider_results').fetchone()[0]==1
        assert [x[0] for x in c.execute('SELECT result FROM dispatch_attempts ORDER BY number')]==['lease_expired','settled']

def test_crash_before_dispatch_never_resends(setup):
    s,a,clock=setup; start(s,a); j=a.claim(); clock.advance(10)
    recovery=a.claim(); assert recovery.mode=='verify'; assert not a.finish(j,Outcome('settled','old'))
    assert a.finish(recovery,Outcome('unknown')); assert queue(s)['mode']=='verify'
    assert not a.verify()

def test_unknown_backoff_dlq_and_resolution(setup):
    s,a,clock=setup; r=start(s,a); j=a.claim(); a.finish(j,Outcome('unknown'))
    assert a.claim() is None and queue(s)['due_at']==1002
    clock.advance(2); j2=a.claim(); assert j2.mode=='verify'; a.finish(j2,Outcome('unknown'))
    clock.advance(4); j3=a.claim(); assert j3.mode=='verify'; a.finish(j3,Outcome('unknown'))
    assert queue(s)['state']=='review'; assert a.claim() is None
    assert s.report('alice',r)['balances']['reserved:alice']==60
    with pytest.raises(DomainError): a.review_resolution(j.id,'e1','unknown')
    a.review_resolution(j.id,'e2','settled','trusted-local-reference')
    assert queue(s)['state']=='done'; assert s.report('alice',r)['status']=='successful'; assert not a.verify()
    with s.connect() as c: assert c.execute('SELECT resolved_at FROM dead_letters').fetchone()[0] is not None

def test_definitely_not_sent_retry_same_key(setup):
    s,a,clock=setup; start(s,a); j=a.claim(); a.finish(j,Outcome('not_sent'))
    assert a.claim() is None; clock.advance(2); j2=a.claim()
    assert j2.key==j.key and j2.mode=='dispatch'; assert not a.finish(j,Outcome('failed'))
    a.finish(j2,Outcome('settled','local-ref')); assert not a.verify()

def test_provider_exception_redacted(setup):
    s,a,_=setup; start(s,a)
    class Broken:
        def dispatch(self,j): raise TimeoutError('SECRET_PROVIDER_TOKEN')
    assert a.work_once(Broken()); assert queue(s)['mode']=='verify'
    with s.connect() as c: assert c.execute('SELECT result FROM dispatch_attempts').fetchone()[0]=='unknown'

def test_eligibility_revoked_before_claim(setup):
    s,a,_=setup; r=start(s,a); s.fixture_eligibility('alice',False)
    assert a.claim() is None; assert queue(s)['reason']=='ELIGIBILITY_REVOKED'
    assert s.report('alice',r)['balances']['reserved:alice']==60
    assert not a.verify()

def test_eligibility_revoked_after_dispatch_verify_allowed(setup):
    s,a,clock=setup; r=start(s,a); j=a.claim(); p=LocalFixtureProvider(s); p.dispatch(j)
    s.fixture_eligibility('alice',False); clock.advance(10)
    assert a.work_once(p); report=s.report('alice',r)
    assert report['allocations'][0]['status']=='successful' and report['allocations'][1]['status']=='waiting'
    s.fixture_eligibility('alice',True); a.schedule(); assert s.report('alice',r)['status']=='successful'; assert not a.verify()

def test_invalid_outcome_is_unknown(setup):
    s,a,_=setup; start(s,a); j=a.claim(); a.finish(j,Outcome('settled','bad ref'))
    assert queue(s)['mode']=='verify'; assert not a.verify()

def test_direct_fixture_terminal_closes_lease(setup):
    s,a,_=setup; start(s,a); j=a.claim(); s.fixture_outcome(j.id,'manual-fixture','failed')
    assert not a.finish(j,Outcome('settled','late')); assert queue(s)['state']=='done'
    with s.connect() as c: assert c.execute('SELECT result FROM dispatch_attempts').fetchone()[0]=='superseded_by_outcome'
    assert not a.verify()

def test_migrate_legacy_unresolved_safely(setup):
    s,a,_=setup; start(s,a)
    with s.tx() as c:
        c.execute('DROP TRIGGER payout_enqueue'); c.execute('DROP TRIGGER payout_queue_terminal'); c.execute('DROP TRIGGER payout_queue_unknown')
        c.execute('DROP TABLE dead_letters'); c.execute('DROP TABLE dispatch_attempts'); c.execute('DROP TABLE dispatch_queue')
    new=Automation(Store(s.path),clock=a.clock)
    assert new.claim().mode=='verify'; assert not new.verify()

def test_recovery_budget_exhausted_on_lease_expiry(setup):
    s,a,clock=setup; r=start(s,a); b=Automation(s,clock=clock,lease_seconds=10,max_attempts=1)
    b.claim(); clock.advance(10); assert b.claim() is None
    assert queue(s)['state']=='review'; assert s.report('alice',r)['balances']['reserved:alice']==60; assert not b.verify()
