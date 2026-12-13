"""Invite-only hosted mode, using only disposable local test identities."""
from unittest.mock import Mock
import pytest
from paysplit.auth import Auth,AuthError,allowed_emails_from_env
from paysplit.store import Store

def test_invitation_restricts_registration_and_existing_sessions(tmp_path):
    store=Store(tmp_path/'invite.db')
    mail=Mock()
    password='disposable test password'
    email='invited@example.com'
    auth=Auth(store,mail,allowed_emails={email})
    auth.migrate()
    with pytest.raises(AuthError,match='SANDBOX_INVITE_REQUIRED'):
        auth.register('other@example.com','Other','User',password,password,'peer')
    mail.send.assert_not_called()
    auth.request_challenge('other@example.com','verify','peer')
    mail.send.assert_not_called()
    auth.register(email,'Invited','User',password,password,'peer')
    token=mail.send.call_args.args[2]
    auth.verify(token,'peer')
    session=auth.login(email,password,'peer')['access_token']
    assert auth.resolve(session)['email']==email
    restricted=Auth(store,mail,allowed_emails={'replacement@example.com'})
    with pytest.raises(AuthError,match='UNAUTHENTICATED'):
        restricted.resolve(session)
    with pytest.raises(AuthError,match='INVALID_CREDENTIALS'):
        restricted.login(email,password,'peer')

def test_allowlist_format(monkeypatch):
    monkeypatch.delenv('PAYSPLIT_ALLOWED_EMAILS',raising=False)
    assert allowed_emails_from_env() is None
    monkeypatch.setenv('PAYSPLIT_ALLOWED_EMAILS','ALICE@example.com, bob@example.com')
    assert allowed_emails_from_env()=={'alice@example.com','bob@example.com'}
    monkeypatch.setenv('PAYSPLIT_ALLOWED_EMAILS','')
    with pytest.raises(ValueError): allowed_emails_from_env()

def test_hosted_mode_configuration(monkeypatch):
    pytest.importorskip('psycopg')
    from paysplit.sandbox import REQUIRED
    from paysplit.hosted import hosted_configuration
    for k in REQUIRED: monkeypatch.setenv(k,'fixture-placeholder')
    for k in ('PAYSPLIT_LOCAL_ONLY','PAYSPLIT_DEV_TOKENS'):monkeypatch.delenv(k,raising=False)
    settings={'PAYSPLIT_AUTH_MODE':'smtp','PAYSPLIT_WALLET_SANDBOX':'1','PAYSPLIT_PUBLIC_SANDBOX_ACK':'1',
        'PAYSPLIT_ALLOWED_EMAILS':'invited@example.com','HEPAID_TEST_SECRET_KEY':'hp_test_sk_fixture',
        'HEPAID_WEBHOOK_SECRET':'whsec_fixture','SMTP_PORT':'2525','SMTP_TLS_MODE':'starttls',
        'DATABASE_URL':'postgresql://fixture@db.example.com/sandbox?sslmode=verify-full',
        'PORT':'10000','RENDER':'true'}
    for k,v in settings.items():monkeypatch.setenv(k,v)
    assert hosted_configuration()==10000
    for k,v in [('PAYSPLIT_PUBLIC_SANDBOX_ACK','0'),('PAYSPLIT_ALLOWED_EMAILS',''),
                ('DATABASE_URL','postgresql://fixture@db.example.com/sandbox?sslmode=disable'),
                ('SMTP_PORT','587'),('PORT','0')]:
        with monkeypatch.context() as m:
            m.setenv(k,v)
            with pytest.raises(ValueError):hosted_configuration()
