from concurrent.futures import ThreadPoolExecutor
from datetime import date
import sqlite3
import pytest
from paysplit.domain import DomainError, Rule, expected_date, parse_ngn, preview
from paysplit.store import Store

@pytest.fixture
def store(tmp_path):
    s=Store(tmp_path/'test.db'); s.fixture_user('alice',True); return s

def rule(s,id,kind,method,value,priority,user='alice'):
    s.add_destination(user,id,kind); s.save_rule(user,'r-'+id,id,method,value,priority,True)

def run(s, amount=30000000, cycle='2026-12'):
    s.fixture_confirm_salary('alice','salary1',cycle,amount)
    return s.start_run('alice','salary1','automatic')

@pytest.mark.parametrize('value,expected',[('0.01',1),('12.30',1230),('600000',60000000)])
def test_money(value,expected): assert parse_ngn(value)==expected

@pytest.mark.parametrize('value',['0','-1','1.001','1e3','1,000',1.2,True])
def test_invalid_money(value):
    with pytest.raises(DomainError): parse_ngn(value)

def test_dates():
    assert expected_date(31,date(2028,2,1))==date(2028,2,29)
    assert expected_date(31,date(2026,2,1))==date(2026,2,28)
    assert expected_date(1,date(2026,12,2))==date(2027,1,1)

def test_priority_preview():
    rules=[Rule('b','b','wallet','percentage',1000,2,2),Rule('a','a','wallet','fixed',200000,1,1),Rule('c','c','wallet','fixed',900000,3,3),Rule('d','d','wallet','fixed',100,4,4)]
    p=preview(300001,300001,rules)
    assert [r['allocated_minor'] for r in p['rows']]==[200000,30000,0,100]
    assert p['remaining_minor']==69901

def test_zero_rounding():
    p=preview(1,1,[Rule('a','a','wallet','percentage',1,1,1)])
    assert p['rows'][0]['status']=='skipped_zero' and p['remaining_minor']==1

@pytest.mark.parametrize('priority',[0,11,True])
def test_invalid_priority(priority):
    with pytest.raises(DomainError): Rule('r','d','wallet','fixed',10,priority,1)

def test_duplicate_destination(store):
    rule(store,'wallet','wallet','fixed',100,1)
    with pytest.raises(DomainError,match='DESTINATION_ALREADY_HAS_RULE'): store.save_rule('alice','other','wallet','fixed',50,1)

def test_eligibility_and_ownership(store):
    store.fixture_user('bob',False); store.add_destination('bob','bobwallet','wallet')
    store.save_rule('bob','draft','bobwallet','fixed',100,1)
    with pytest.raises(DomainError,match='FINANCIAL_ACTION_BLOCKED'): store.save_rule('bob','draft','bobwallet','fixed',100,1,True)
    with pytest.raises(DomainError): store.save_rule('alice','other','bobwallet','fixed',100,1)
    with pytest.raises(DomainError): store.fixture_confirm_salary('bob','b1','2026-12',100)

def test_mixed_rules_and_unknown(store):
    rule(store,'tithe','beneficiary','percentage',1000,1)
    rule(store,'mother','beneficiary','fixed',10000000,2)
    rule(store,'savings','wallet','fixed',20000000,3)
    rule(store,'brother','beneficiary','fixed',5000000,4)
    r=run(store); report=store.report('alice',r); first=report['allocations'][0]
    assert report['balances']['reserved:alice']==3000000
    store.fixture_outcome(first['id'],'e1','unknown')
    assert store.report('alice',r)['allocations'][1]['status']=='waiting'
    store.fixture_outcome(first['id'],'e2','settled','provider1')
    second=store.report('alice',r)['allocations'][1]
    store.fixture_outcome(second['id'],'e3','settled','provider2')
    rows=store.report('alice',r)['allocations']; assert rows[2]['status']=='skipped_insufficient'
    store.fixture_outcome(rows[3]['id'],'e4','settled','provider3')
    store.fixture_outcome(rows[3]['id'],'e4','settled','provider3')
    report=store.report('alice',r)
    assert report['status']=='partially_completed' and report['balances']['salary:alice']==12000000
    assert not store.verify()

def test_failure_releases_and_continues(store):
    rule(store,'bank','beneficiary','fixed',80,1); rule(store,'saving','wallet','fixed',90,2)
    r=run(store,100); a=store.report('alice',r)['allocations'][0]
    store.fixture_outcome(a['id'],'failed1','failed')
    p=store.report('alice',r)
    assert p['balances']=={'salary:alice':10,'reserved:alice':0,'wallet:saving':90}
    assert p['status']=='partially_completed' and not store.verify()
    with pytest.raises(DomainError): store.fixture_outcome(a['id'],'late','settled','provider')

def test_concurrent_duplicate_receipts_and_runs(store):
    rule(store,'saving','wallet','fixed',50,1)
    def worker(i):
        store.fixture_confirm_salary('alice','salary1','2026-12',100)
        return store.start_run('alice','salary1','automatic' if i%2 else 'manual')
    with ThreadPoolExecutor(max_workers=8) as pool: ids=list(pool.map(worker,range(16)))
    assert len(set(ids))==1
    assert store.report('alice',ids[0])['balances']['wallet:saving']==50
    assert not store.verify()
    with pytest.raises(DomainError,match='RECEIPT_CONFLICT'): store.fixture_confirm_salary('alice','salary1','2026-12',101)
    store.fixture_confirm_salary('alice','salary2','2026-12',100)
    with pytest.raises(DomainError,match='CYCLE_ALREADY_CLAIMED'): store.start_run('alice','salary2','manual')

def test_snapshot_and_equal_priority(store):
    rule(store,'bank','beneficiary','fixed',20,1); rule(store,'saving','wallet','fixed',30,1)
    r=run(store,100); a=store.report('alice',r)['allocations'][0]
    store.save_rule('alice','r-saving','saving','fixed',80,1,True)
    store.fixture_outcome(a['id'],'ok','settled','provider')
    assert store.report('alice',r)['balances']['wallet:saving']==30

def test_immutable_and_unbalanced(store):
    r=run_with_wallet(store)
    with store.connect() as c:
        with pytest.raises(sqlite3.IntegrityError): c.execute('UPDATE entries SET amount=1')
        with pytest.raises(sqlite3.IntegrityError): c.execute('DELETE FROM journals')
        with pytest.raises(sqlite3.IntegrityError): c.execute("INSERT INTO entries(journal_id,account_id,side,amount) VALUES ('receipt:salary1','clearing','D',1)")
    with pytest.raises(sqlite3.IntegrityError):
        with store.tx() as c:
            c.execute("INSERT INTO journals(id) VALUES ('bad')")
            c.execute("INSERT INTO entries(journal_id,account_id,side,amount) VALUES ('bad','clearing','D',1)")
            c.execute("UPDATE journals SET sealed=1 WHERE id='bad'")
    assert not store.verify()

def run_with_wallet(store):
    rule(store,'saving','wallet','fixed',50,1); return run(store,100)

def test_revocation_pauses_next_rule(store):
    rule(store,'bank','beneficiary','fixed',20,1); rule(store,'saving','wallet','fixed',30,2)
    r=run(store,100); a=store.report('alice',r)['allocations'][0]
    store.fixture_eligibility('alice',False)
    store.fixture_outcome(a['id'],'ok','settled','provider')
    assert store.report('alice',r)['allocations'][1]['status']=='waiting'
    with pytest.raises(DomainError): store.resume('alice',r)
    store.fixture_eligibility('alice',True); store.resume('alice',r)
    assert store.report('alice',r)['status']=='successful'

def test_other_user_cannot_read_run(store):
    r=run_with_wallet(store); store.fixture_user('bob',True)
    with pytest.raises(DomainError): store.report('bob',r)

def test_persistence(tmp_path):
    path=tmp_path/'persistent.db'; s=Store(path); s.fixture_user('alice',True); r=run_with_wallet(s)
    reopened=Store(path); assert reopened.report('alice',r)['balances']['wallet:saving']==50
    assert not reopened.verify()

def test_rollback_on_provider_reference_collision(store):
    rule(store,'a','beneficiary','fixed',20,1); rule(store,'b','beneficiary','fixed',30,2)
    r=run(store,100); a,b=store.report('alice',r)['allocations']; store.fixture_outcome(a['id'],'e1','settled','same')
    with pytest.raises(sqlite3.IntegrityError): store.fixture_outcome(b['id'],'e2','settled','same')
    assert store.report('alice',r)['balances']['reserved:alice']==30
    assert not store.verify()
