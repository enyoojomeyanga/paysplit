"""Real PostgreSQL integration tests against a disposable, isolated schema."""
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from paysplit.api import create_app
from paysplit.automation import Automation, LocalFixtureProvider, Outcome
from paysplit.postgres import PostgresStore, translate


def test_parameter_translation():
    assert translate('SELECT * FROM users WHERE id=?') == 'SELECT * FROM users WHERE id=%s'
    assert translate('INSERT OR IGNORE INTO t VALUES (?)') == 'INSERT INTO t VALUES (%s) ON CONFLICT DO NOTHING'


@pytest.fixture
def pg():
    dsn = os.environ.get('PAY_SPLIT_TEST_DATABASE_URL')
    if not dsn:
        pytest.skip('Dedicated PostgreSQL test DSN not configured')
    import psycopg
    from psycopg import sql
    schema = 'ps_test_' + uuid4().hex
    store = PostgresStore(dsn, schema)
    try:
        store.migrate()
        store.fixture_user('alice', True)
        store.fixture_user('bob', False)
        store.add_destination('alice','bank','beneficiary')
        store.save_rule('alice','bank-rule','bank','fixed',6000,1,True)
        store.add_destination('alice','wallet','wallet')
        store.save_rule('alice','wallet-rule','wallet','fixed',3000,2,True)
        yield store
    finally:
        with psycopg.connect(dsn, autocommit=True) as c:
            c.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))


def receipt(pg):
    pg.fixture_confirm_salary('alice','salary1','2026-12',10000)


def test_idempotent_migration(pg):
    pg.migrate()
    assert pg.health() == 1
    with pg.connect() as c:
        assert c.execute('SELECT count(*) FROM users').fetchone()[0] == 2


def test_concurrent_runs_and_claims(pg):
    receipt(pg)
    with ThreadPoolExecutor(max_workers=4) as pool:
        runs = list(pool.map(lambda _: pg.start_run('alice','salary1','manual'), range(8)))
    assert len(set(runs)) == 1
    a = Automation(pg)
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(lambda _: a.claim(), range(8)))
    assert len([j for j in claims if j]) == 1
    assert not a.verify()


def test_settlement_and_report(pg):
    receipt(pg)
    a = Automation(pg)
    run = a.schedule()[0]
    assert a.work_once(LocalFixtureProvider(pg))
    assert not a.work_once(LocalFixtureProvider(pg))
    report = pg.report('alice',run)
    assert report['status'] == 'successful'
    assert report['balances'] == {'salary:alice':1000,'reserved:alice':0,'wallet:wallet':3000}
    assert not a.verify()
    with TestClient(create_app(pg,{'a'*40:'alice','b'*40:'bob'})) as client:
        headers = {'Authorization':'Bearer '+'a'*40}
        assert client.get('/v1/me/summary',headers=headers).json()['beneficiary_settled_minor'] == 6000
        assert client.get('/v1/statements/json',headers=headers).json()['closing_minor'] == report['balances']
        assert client.get('/v1/transactions?search=salary1',headers=headers).status_code == 200
        assert client.get('/v1/me/summary',headers={'Authorization':'Bearer '+'b'*40}).json()['salary_received_minor'] == 0


def test_failed_payout_releases_reservation(pg):
    receipt(pg)
    a = Automation(pg)
    run = a.schedule()[0]
    assert a.finish(a.claim(), Outcome('failed'))
    assert pg.report('alice',run)['balances'] == {'salary:alice':7000,'reserved:alice':0,'wallet:wallet':3000}
    assert not a.verify()


def test_sealed_ledger_is_immutable(pg):
    receipt(pg)
    with pytest.raises(sqlite3.IntegrityError):
        with pg.tx() as c:
            c.execute('UPDATE entries SET amount=1')
    with pytest.raises(sqlite3.IntegrityError):
        with pg.tx() as c:
            c.execute("INSERT INTO entries(journal_id,account_id,side,amount) VALUES ('receipt:salary1','clearing','D',1)")
    assert not pg.verify()


def test_unsealed_journal_cannot_commit(pg):
    with pytest.raises(sqlite3.IntegrityError):
        with pg.tx() as c:
            c.execute("INSERT INTO journals(id) VALUES ('incomplete')")
    with pg.connect() as c:
        assert c.execute("SELECT count(*) FROM journals WHERE id='incomplete'").fetchone()[0] == 0


def test_outbox_fault_rolls_back_everything(pg):
    receipt(pg)
    with pg.tx() as c:
        c.execute("""CREATE FUNCTION fail_queue() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'fault injection' USING ERRCODE='23514'; END; $$""")
        c.execute("CREATE TRIGGER fail_queue BEFORE INSERT ON dispatch_queue FOR EACH ROW EXECUTE FUNCTION fail_queue()")
    with pytest.raises(sqlite3.IntegrityError):
        Automation(pg).schedule()
    with pg.connect() as c:
        for table in ('runs','allocations','payout_jobs','dispatch_queue'):
            assert c.execute('SELECT count(*) FROM '+table).fetchone()[0] == 0
    assert not pg.verify()
