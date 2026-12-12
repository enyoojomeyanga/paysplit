import csv
import io
import sqlite3
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient
from paysplit.store import Store
from paysplit.api import create_app
from paysplit.administration import provision_admin
from paysplit.reporting import statement

A='a'*40; B='b'*40; ADMIN='c'*40

def auth(t=A): return {'Authorization':'Bearer '+t}

@pytest.fixture
def env(tmp_path):
    s=Store(tmp_path/'report.db'); s.fixture_user('alice',True); s.fixture_user('bob',False)
    provision_admin(s,'operator'); s.fixture_confirm_salary('alice','salary1','2026-12',10000)
    s.add_destination('alice','wallet1','wallet'); s.save_rule('alice','rule1','wallet1','fixed',3000,1,True)
    s.add_destination('alice','beneficiary1','beneficiary'); s.save_rule('alice','rule2','beneficiary1','fixed',4000,2,True)
    run=s.start_run('alice','salary1','automatic')
    with TestClient(create_app(s,{A:'alice',B:'bob'},admin_tokens={ADMIN:'operator'})) as c:
        yield s,c,run

def get(c,path,t=A): return c.get(path,headers=auth(t))

def test_summary_pending(env):
    s,c,_=env; d=get(c,'/v1/me/summary').json()
    assert (d['salary_received_minor'],d['salary_available_minor'],d['wallet_balance_minor'],d['reserved_minor'],d['beneficiary_settled_minor'])==(10000,3000,3000,4000,0)
    assert get(c,'/v1/me/summary',B).json()['salary_received_minor']==0
    assert not s.verify()

def test_history_filters_and_pagination(env):
    _,c,_=env; rows=get(c,'/v1/transactions').json(); assert len(rows)==3
    assert get(c,'/v1/transactions?status=pending').json()[0]['actual_minor']==0
    assert len(get(c,'/v1/transactions?kind=salary&cycle=2026-12&search=salary1').json())==1
    assert get(c,'/v1/transactions?search=%27%20OR%201%3D1').json()==[]
    assert len(get(c,'/v1/transactions?limit=1').json())==1
    assert get(c,'/v1/transactions?limit=101').status_code==422
    assert get(c,'/v1/transactions',B).json()==[]

def test_transaction_isolation(env):
    _,c,_=env; assert get(c,'/v1/transactions/salary/salary1',B).status_code==404
    assert get(c,'/v1/transactions/salary/salary1/receipt.pdf',B).status_code==404
    assert c.get('/v1/transactions').status_code==401

def test_receipt_gate_and_pdf(env):
    s,c,_=env; row=get(c,'/v1/transactions?status=pending').json()[0]; path='/v1/transactions/beneficiary_transfer/'+row['reference']+'/receipt.pdf'
    assert get(c,path).status_code==409
    s.fixture_outcome(row['reference'],'evt1','settled','provider1')
    res=get(c,path); assert res.status_code==200 and res.content.startswith(b'%PDF-') and res.headers['cache-control']=='no-store'
    assert get(c,'/v1/me/summary').json()['beneficiary_settled_minor']==4000
    assert not s.verify()

def test_failed_payout_and_compensation(env):
    s,c,_=env; row=get(c,'/v1/transactions?status=pending').json()[0]; s.fixture_outcome(row['reference'],'evt1','failed')
    d=get(c,'/v1/me/summary').json(); assert d['salary_available_minor']==7000 and d['reserved_minor']==0 and d['beneficiary_settled_minor']==0
    assert get(c,'/v1/transactions?status=failed').json()[0]['actual_minor']==0
    assert get(c,'/v1/transactions/beneficiary_transfer/'+row['reference']+'/receipt.pdf').status_code==409
    assert not s.verify()

def test_statement_reconciles_and_csv(env):
    s,c,_=env; report=get(c,'/v1/statements/json').json(); balances=get(c,'/v1/me/balances').json()['balances_minor']; assert report['closing_minor']==balances
    assert report['opening_minor']==dict.fromkeys(balances,0)
    for account in balances:
        assert sum(r['delta_minor'] for r in report['entries'] if r['account_id']==account)==balances[account]
    rows=list(csv.DictReader(io.StringIO(get(c,'/v1/statements/csv').text)))
    assert len([r for r in rows if r['record_type']=='entry'])==len(report['entries'])
    assert get(c,'/v1/statements/pdf').content.startswith(b'%PDF-')
    assert get(c,'/v1/statements/json',B).json()['entries']==[]

def test_period_and_legacy(env):
    s,c,_=env; assert get(c,'/v1/statements/json?start=2027-01-01&end=2026-01-01').status_code==422
    day=datetime.now(timezone.utc).date().isoformat()
    assert get(c,f'/v1/statements/json?start={day}&end={day}').json()['closing_minor']==get(c,'/v1/me/balances').json()['balances_minor']
    with s.tx() as db:
        # Emulate a pre-v0.5 journal, which has no recorded timestamp.
        db.execute('DROP TRIGGER journal_clock_no_delete')
        db.execute('DELETE FROM journal_clock WHERE journal_id=?',('receipt:salary1',))
    assert get(c,f'/v1/statements/json?start={day}').status_code==409
    assert get(c,'/v1/statements/json').json()['legacy_undated']==1

def test_admin_boundary(env):
    s,c,_=env; assert get(c,'/v1/admin/overview',A).status_code==403
    assert c.get('/v1/admin/overview').status_code==401
    assert get(c,'/v1/me/summary',ADMIN).status_code==401
    d=get(c,'/v1/admin/overview',ADMIN).json(); assert d['total_users']==2 and d['eligible_fixture_users']==1 and d['confirmed_salary_minor']==10000
    with s.tx() as db: db.execute("UPDATE administrators SET active=0 WHERE id='operator'")
    assert get(c,'/v1/admin/overview',ADMIN).status_code==403

def test_overlapping_tokens(env):
    s,_,_=env
    with pytest.raises(ValueError): create_app(s,{A:'alice'},admin_tokens={A:'operator'})

def test_admin_reads_audited_and_immutable(env):
    s,c,run=env
    assert get(c,'/v1/admin/users?search=ali',ADMIN).json()[0]['id']=='alice'
    assert len(get(c,'/v1/admin/users/alice',ADMIN).json()['rules'])==2
    assert len(get(c,'/v1/admin/users/alice/transactions',ADMIN).json())==3
    assert len(get(c,'/v1/admin/runs/'+run,ADMIN).json()['allocations'])==2
    assert get(c,'/v1/admin/salary-receipts',ADMIN).json()[0]['amount_minor']==10000
    assert get(c,'/v1/admin/dead-letters',ADMIN).json()==[]
    rows=get(c,'/v1/admin/audit',ADMIN).json()
    assert any(x['action']=='user_viewed' and x['actor_id']=='operator' for x in rows)
    assert any(x['action']=='rule_created' for x in rows)
    with pytest.raises(sqlite3.IntegrityError):
        with s.tx() as db: db.execute('DELETE FROM audit_log')

def test_notifications_dedup_read_and_owner(env):
    s,c,_=env; rows=get(c,'/v1/notifications').json(); assert len(rows)==1 and rows[0]['event']=='salary_received'
    s.fixture_confirm_salary('alice','salary1','2026-12',10000)
    assert len(get(c,'/v1/notifications').json())==1
    path='/v1/notifications/'+str(rows[0]['id'])+'/read'
    assert c.put(path,headers=auth(B)).status_code==404
    first=c.put(path,headers=auth()).json()['read_at']; assert first
    assert c.put(path,headers=auth()).json()['read_at']==first
    assert get(c,'/v1/notifications?unread=true').json()==[]
    row=get(c,'/v1/transactions?status=pending').json()[0]; s.fixture_outcome(row['reference'],'evt1','settled','ref1'); s.fixture_outcome(row['reference'],'evt1','settled','ref1')
    assert {n['event'] for n in get(c,'/v1/notifications?unread=true').json()}=={'payout_settled','split_successful'}

def test_notification_rollback(env):
    s,c,_=env
    with s.tx() as db: db.execute("CREATE TRIGGER fail_notification BEFORE INSERT ON notifications WHEN NEW.event='salary_received' BEGIN SELECT RAISE(ABORT,'fixture fault'); END")
    with pytest.raises(sqlite3.IntegrityError): s.fixture_confirm_salary('alice','salary2','2027-01',200)
    assert get(c,'/v1/me/summary').json()['salary_received_minor']==10000 and not s.verify()

def test_no_admin_money_mutation_route(env):
    _,c,_=env
    assert c.post('/v1/admin/pay-ins',headers=auth(ADMIN),json={'amount_minor':100}).status_code==404
    assert c.post('/v1/admin/users/alice/eligibility',headers=auth(ADMIN),json={'eligible':True}).status_code==404

def test_data_export_scope_and_no_cache(env):
    _,c,_=env
    a=get(c,'/v1/me/export'); b=get(c,'/v1/me/export',B)
    assert a.headers['cache-control']=='no-store'
    assert a.json()['user_id']=='alice' and len(a.json()['transactions'])==3
    assert b.json()['user_id']=='bob' and b.json()['transactions']==[] and b.json()['destinations']==[]
    assert 'idempotency_key' not in a.text and ADMIN not in a.text

def test_metadata_immutable(env):
    s,_,_=env
    with pytest.raises(sqlite3.IntegrityError):
        with s.tx() as db: db.execute('UPDATE journal_clock SET recorded_at=?',('2020-01-01',))
