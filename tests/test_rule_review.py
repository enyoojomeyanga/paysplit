from unittest.mock import Mock
import pytest
from test_hepaid_ledger import env,USER,RECIPIENT
from paysplit.configuration import Configuration
from paysplit.hepaid_outbound import Outbound
from paysplit.hepaid_authorizations import Authorizations
from paysplit.rule_review import RuleReview
from paysplit.domain import DomainError

def service(env):
    store,ledger,_=env
    Outbound(ledger).migrate()
    Configuration(ledger).migrate()
    return store,ledger,RuleReview(ledger)

def test_review_save_and_stale_revision(env):
    store,ledger,rules=service(env)
    store.add_destination(USER,'goal-review','wallet')
    proposed=dict(method='fixed',value=50000,priority=1,active=True)
    review=rules.review(USER,'goal-review',**proposed)
    with store.connect() as c:
        assert c.execute("SELECT count(*) FROM rules WHERE destination_id='goal-review'").fetchone()[0]==0
    saved=rules.save(USER,'goal-review',**proposed,revision=review['revision'])
    assert saved['active']
    with pytest.raises(DomainError,match='PREVIEW_STALE'):
        rules.save(USER,'goal-review',**proposed,revision=review['revision'])
    auth=Authorizations(ledger)
    auth.enable(USER,{})
    pause={**proposed,'active':False}
    revision=rules.review(USER,'goal-review',**pause)['revision']
    assert rules.save(USER,'goal-review',**pause,revision=revision)['id']==saved['id']
    with store.connect() as c:
        assert c.execute('SELECT enabled FROM hp_auto_policy WHERE user_id=?',(USER,)).fetchone()[0]==0
    assert not ledger.verify()

def test_review_ownership_eligibility_recipient(env):
    store,ledger,rules=service(env)
    store.add_destination(USER,'bank-review','beneficiary')
    proposal=dict(method='percentage',value=500,priority=2,active=True)
    with pytest.raises(DomainError): rules.review('bob','bank-review',**proposal)
    with pytest.raises(DomainError,match='RECIPIENT_APPROVAL_REQUIRED'):
        rules.review(USER,'bank-review',**proposal)
    auth=Authorizations(ledger)
    provider=Mock();provider.resolve_bank_account.return_value=RECIPIENT
    auth.resolve(provider,USER,'bank-review','058','0000000001')
    auth.approve(USER,'bank-review','058','0000000001','Sandbox Recipient')
    revision=rules.review(USER,'bank-review',**proposal)['revision']
    auth.revoke(USER,'bank-review')
    with pytest.raises(DomainError,match='RECIPIENT_APPROVAL_REQUIRED'):
        rules.save(USER,'bank-review',**proposal,revision=revision)
    store.fixture_eligibility(USER,False)
    with pytest.raises(DomainError,match='FINANCIAL_ACTION_BLOCKED'):
        rules.review(USER,'bank-review',**proposal)
    draft={**proposal,'active':False}
    r=rules.review(USER,'bank-review',**draft)
    assert not rules.save(USER,'bank-review',**draft,revision=r['revision'])['active']


def test_operator_resolve_only_once_and_archived_guard(env):
    from paysplit.recipient_cli import resolve_once
    import sqlite3
    store,ledger,rules=service(env)
    cfg=Configuration(ledger)
    d=cfg.create(USER,'beneficiary','Test recipient','Family')
    provider=Mock()
    provider.resolve_bank_account.return_value=RECIPIENT
    resolve_once(ledger,provider,USER,d['id'],'058','0000000001')
    resolve_once(ledger,provider,USER,d['id'],'058','0000000001')
    provider.resolve_bank_account.assert_called_once()
    cfg.archive(USER,d['id'])
    with pytest.raises(DomainError):
        resolve_once(ledger,provider,USER,d['id'],'058','0000000001')
    provider.resolve_bank_account.assert_called_once()
    with pytest.raises(sqlite3.IntegrityError):
        Authorizations(ledger).approve(USER,d['id'],'058','0000000001','Sandbox Recipient')


def test_named_rule_stale_rename_and_legacy_compatibility(env):
    store,ledger,rules=service(env)
    store.add_destination(USER,'named-goal','wallet')
    arguments=dict(method='percentage',value=1250,priority=1,active=True)
    initial=rules.review(USER,'named-goal',**arguments,name='Emergency reserve')
    saved=rules.save(USER,'named-goal',**arguments,name='Emergency reserve',revision=initial['revision'])
    assert saved['name']=='Emergency reserve'
    assert Configuration(ledger).detail(USER,'named-goal')['rule']['name']=='Emergency reserve'
    Authorizations(ledger).enable(USER,{})
    a=rules.review(USER,'named-goal',**arguments,name='New name')
    b=rules.review(USER,'named-goal',**arguments,name='Stale name')
    assert not a['changes_automatic_consent']
    rules.save(USER,'named-goal',**arguments,name='New name',revision=a['revision'])
    with pytest.raises(DomainError,match='PREVIEW_STALE'):
        rules.save(USER,'named-goal',**arguments,name='Stale name',revision=b['revision'])
    omitted=rules.review(USER,'named-goal',**arguments)
    assert omitted['name']=='New name'
    rules.save(USER,'named-goal',**arguments,revision=omitted['revision'])
    assert Configuration(ledger).detail(USER,'named-goal')['rule']['name']=='New name'
    with store.connect() as c:
        assert c.execute('SELECT enabled FROM hp_auto_policy WHERE user_id=?',(USER,)).fetchone()[0]==1
    with pytest.raises(DomainError,match='INVALID_RULE_NAME'):
        rules.review(USER,'named-goal',**arguments,name='x'*81)
    Configuration(ledger).migrate()
    assert Configuration(ledger).detail(USER,'named-goal')['rule']['name']=='New name'
    assert not ledger.verify()
