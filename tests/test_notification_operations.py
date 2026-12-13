"""Synthetic provider and SMTP fixtures; no network calls."""
from datetime import datetime,timezone
from unittest.mock import Mock
import pytest
from test_hepaid_ledger import env,USER,SCOPE,prepare,incoming,transfer,NOW
from paysplit.auth import Auth,password_hash
from paysplit.hepaid_outbound import Outbound
from paysplit.configuration import Configuration
from paysplit.notification_delivery import NotificationDelivery
from paysplit.admin_payins import AdminPayins
from paysplit.domain import DomainError

def setup(env):
    store,ledger,_=env
    auth=Auth(store,Mock()); auth.migrate()
    with store.tx() as c:
        c.execute("""INSERT INTO auth_identities(id,email,first_name,last_name,password_hash,role,verified_at)
                  VALUES (?,?,?,?,?,'customer',1)""",(USER,'alice@example.com','Alice','Test',password_hash('fixture password long')))
    admin=auth.provision_admin('admin@example.com','Admin','Test','long fixture password')
    Outbound(ledger).migrate()
    cfg=Configuration(ledger); cfg.migrate()
    return admin,cfg

def test_delivery_dedup_and_fee_receipt(env):
    store,ledger,_=env
    setup(env)
    run,aid,ref=prepare(env)
    ledger.outcome(transfer(env,ref,'Succeeded','success-event'),'success-event',USER,aid)
    mail=Mock()
    worker=NotificationDelivery(store,mail,clock=lambda:NOW)
    worker.migrate();worker.enqueue();worker.enqueue()
    assert worker.work_once() and worker.work_once()
    assert not worker.work_once()
    assert mail.send_notice.call_count==2
    bodies=[x.args[2] for x in mail.send_notice.call_args_list]
    assert any('Amount: 100000 kobo. Fee: 2500 kobo.' in body for body in bodies)
    assert any('Net: 246250 kobo.' in body for body in bodies)
    with store.connect() as c:
        assert c.execute("SELECT count(*) FROM hp_mail_queue WHERE state='sent'").fetchone()[0]==2
    assert not ledger.verify()

def test_ambiguous_smtp_no_resend(env):
    store,ledger,_=env
    setup(env)
    prepare(env)
    mail=Mock();mail.send_notice.side_effect=TimeoutError()
    worker=NotificationDelivery(store,mail,clock=lambda:NOW)
    worker.migrate();worker.enqueue()
    assert worker.work_once()
    worker.enqueue()
    assert not worker.work_once()
    assert mail.send_notice.call_count==1
    with store.connect() as c:
        assert c.execute('SELECT state FROM hp_mail_queue').fetchone()[0]=='review'

def test_optional_monthly_summary_disabled(env):
    store,ledger,_=env
    _,cfg=setup(env)
    prepare(env)
    cfg.set_preferences(USER,31,False)
    mail=Mock()
    worker=NotificationDelivery(store,mail,clock=lambda:datetime(2027,1,5,tzinfo=timezone.utc).timestamp())
    worker.migrate();worker.monthly();worker.monthly()
    assert worker.work_once()
    assert not worker.work_once()
    mail.send_notice.assert_not_called()
    with store.connect() as c:
        assert c.execute('SELECT state FROM hp_mail_queue').fetchone()[0]=='suppressed'

def test_payin_preparation_no_balance_credit_and_receipt_link(env):
    store,ledger,_=env
    admin,_=setup(env)
    store.add_destination(USER,'goal','wallet')
    store.save_rule(USER,'goal-rule','goal','fixed',50000,1,True)
    provider=Mock()
    provider.wallet.return_value={**SCOPE,'id':'wallet-1','reference':'wallet-alice',
        'status':'Active','customer':{'externalId':USER},'link':None,
        'fundingAccount':{'gateway':'monnify','accounts':[{'bankCode':'035','accountNumber':'0000000001','accountName':'Sandbox Alice'}]}}
    service=AdminPayins(ledger,provider,clock=lambda:datetime(2026,12,9,tzinfo=timezone.utc))
    service.migrate()
    with pytest.raises(DomainError): service.prepare('not-admin',USER,'test-1',250000)
    pending=service.prepare(admin,USER,'test-1',250000)
    assert pending['status']=='awaiting_provider_funding'
    assert pending['funding_account']['bankCode']=='035'
    assert pending['rules'][0]['requested_minor']==50000
    assert service.prepare(admin,USER,'test-1',250000)['id']==pending['id']
    with store.connect() as c:
        assert c.execute('SELECT count(*) FROM hp_credit').fetchone()[0]==0
    with pytest.raises(DomainError): service.link_receipt(admin,'test-1','credit-1')
    rid=ledger.credit(incoming(env),'credit-event',USER)
    linked=service.link_receipt(admin,'test-1','credit-1')
    assert linked['status']=='provider_credit_linked' and linked['receipt_id']==rid
    assert service.link_receipt(admin,'test-1','credit-1')==linked
    service.prepare(admin,USER,'test-2',250000)
    with pytest.raises(DomainError,match='PAYIN_RECEIPT_ALREADY_LINKED'): service.link_receipt(admin,'test-2','credit-1')
    assert not ledger.verify()

def test_payin_requires_monnify_account(env):
    store,ledger,_=env
    admin,_=setup(env)
    store.add_destination(USER,'goal','wallet')
    store.save_rule(USER,'goal-rule','goal','fixed',100,1,True)
    provider=Mock()
    provider.wallet.return_value={**SCOPE,'id':'wallet-1','reference':'wallet-alice','status':'Active',
        'customer':{'externalId':USER},'link':None,'fundingAccount':{'gateway':'other','accounts':[]}}
    service=AdminPayins(ledger,provider); service.migrate()
    with pytest.raises(DomainError,match='MONNIFY_TEST_ACCOUNT_UNAVAILABLE'):
        service.prepare(admin,USER,'test-1',250000)


def test_admin_profile_and_password_reauthentication(env):
    from paysplit.settings import Settings
    from paysplit.auth import AuthError
    store,ledger,_=env
    admin,_=setup(env)
    auth=Auth(store,Mock())
    settings=Settings(auth);settings.migrate()
    with store.tx() as c:
        c.execute('UPDATE auth_identities SET verified_at=1 WHERE id=?',(admin,))
    session=auth.login('admin@example.com','long fixture password','peer')
    identity=auth.resolve(session['access_token'])
    with pytest.raises(AuthError,match='INVALID_CREDENTIALS'):
        settings.edit_admin(identity,'wrong','New','Name','08012345678','peer')
    settings.edit_admin(identity,'long fixture password','New','Name','08012345678','peer')
    profile=settings.admin_profile(auth.resolve(session['access_token']))
    assert profile['first_name']=='New' and profile['phone']=='+2348012345678'
    with pytest.raises(AuthError,match='PASSWORD_MISMATCH'):
        settings.change_password(identity,'long fixture password','new fixture password','mismatch','peer')
    settings.change_password(identity,'long fixture password','new fixture password','new fixture password','peer')
    with pytest.raises(AuthError): auth.resolve(session['access_token'])
    assert auth.login('admin@example.com','new fixture password','peer')['role']=='admin'
