"""Preflight is local by default and redacts even hostile exception text."""
from unittest.mock import Mock, MagicMock
import json
import pytest
from paysplit import preflight
from paysplit.hepaid_http import HePaidError

@pytest.fixture
def settings(monkeypatch):
    for k in ('PAYSPLIT_LOCAL_ONLY','PAYSPLIT_DEV_TOKENS','PAYSPLIT_ALLOWED_EMAILS'):
        monkeypatch.delenv(k,raising=False)
    values={'PAYSPLIT_AUTH_MODE':'smtp','PAYSPLIT_WALLET_SANDBOX':'1',
        'DATABASE_URL':'postgresql://example@db.example.com/test?sslmode=verify-full',
        'SMTP_HOST':'smtp.example.com','SMTP_PORT':'2525','SMTP_USERNAME':'example@example.com',
        'SMTP_PASSWORD':'fixture-only-password','SMTP_FROM':'example@example.com','SMTP_TLS_MODE':'starttls',
        'HEPAID_TEST_SECRET_KEY':'hp_test_sk_fixture','HEPAID_PRODUCT_ID':'product',
        'HEPAID_ORGANIZATION_ID':'org','HEPAID_WEBHOOK_SECRET':'whsec_fixture',
        'DOJAH_SANDBOX_APP_ID':'test_app','DOJAH_SANDBOX_SECRET_KEY':'fixture-secret',
        'DOJAH_SANDBOX_WIDGET_ID':'test_widget'}
    for k,v in values.items(): monkeypatch.setenv(k,v)
    return values

def test_default_is_offline(settings,monkeypatch):
    db=Mock(); hepaid=Mock(); smtp=Mock()
    monkeypatch.setattr(preflight,'database_config',Mock(return_value=db))
    monkeypatch.setattr(preflight,'hepaid_config',Mock(return_value=hepaid))
    monkeypatch.setattr(preflight.SMTPMailer,'from_env',Mock(return_value=smtp))
    probes=[Mock(side_effect=AssertionError('unexpected network')) for _ in range(3)]
    for name,p in zip(('database_probe','hepaid_probe','smtp_probe'),probes):
        monkeypatch.setattr(preflight,name,p)
    result=preflight.report()
    assert result['mode']=='SANDBOX'
    assert all(result[k]['status']=='FORMAT_OK_NOT_CONNECTED' for k in preflight.GROUPS)
    for p in probes:p.assert_not_called()
    assert 'fixture-only-password' not in json.dumps(result)
    assert 'example@example.com' not in json.dumps(result)

def test_independent_probe_and_redaction(settings,monkeypatch):
    monkeypatch.delenv('DOJAH_SANDBOX_SECRET_KEY')
    provider=Mock()
    provider.product.return_value={'secret':'do-not-print-provider-payload'}
    monkeypatch.setattr(preflight,'hepaid_config',Mock(return_value=provider))
    monkeypatch.setattr(preflight,'database_config',Mock(side_effect=ValueError(settings['DATABASE_URL'])))
    smtp=Mock()
    monkeypatch.setattr(preflight,'smtp_probe',smtp)
    result=preflight.report(hepaid=True)
    assert result['hepaid']['status']=='READ_ACCEPTED_SCOPE_NOT_VERIFIED'
    assert result['database']['status']=='INVALID_CONFIGURATION'
    assert result['dojah']=={'status':'MISSING','variables':['DOJAH_SANDBOX_SECRET_KEY']}
    provider.product.assert_called_once()
    smtp.assert_not_called()
    assert settings['DATABASE_URL'] not in json.dumps(result)
    assert 'do-not-print-provider-payload' not in json.dumps(result)
    provider.product.side_effect=HePaidError('sensitive-diagnostic',401)
    assert preflight.report(hepaid=True)['hepaid']=={'status':'AUTH_REJECTED'}

def test_fixture_mode_never_connects(settings,monkeypatch):
    monkeypatch.setenv('PAYSPLIT_LOCAL_ONLY','1')
    configure=Mock(side_effect=AssertionError())
    monkeypatch.setattr(preflight,'hepaid_config',configure)
    r=preflight.report(database=True,smtp=True,hepaid=True)
    assert r['mode']=='BLOCKED'
    assert all(r[k]['status']=='BLOCKED_MODE' for k in preflight.GROUPS)
    configure.assert_not_called()

@pytest.mark.parametrize('mode',['ssl','starttls'])
def test_smtp_auth_only(settings,monkeypatch,mode):
    mailer=preflight.SMTPMailer.from_env()
    mailer.mode=mode
    connector=MagicMock()
    monkeypatch.setattr(preflight.smtplib,'SMTP_SSL' if mode=='ssl' else 'SMTP',connector)
    assert preflight.smtp_probe(mailer)=='AUTHENTICATED_NO_MAIL_SENT'
    session=connector.return_value.__enter__.return_value
    session.login.assert_called_once_with(mailer.username,mailer.password)
    session.send_message.assert_not_called()
    session.sendmail.assert_not_called()
    if mode=='starttls': session.starttls.assert_called_once()

def test_db_read_probe_never_migrates():
    store=MagicMock()
    connection=store.connect.return_value.__enter__.return_value
    connection.execute.return_value.fetchone.return_value=[1]
    assert preflight.database_probe(store)=='CONNECTED_SCHEMA_PRESENT'
    sql=[x.args[0] for x in connection.execute.call_args_list]
    assert 'SET TRANSACTION READ ONLY' in sql
    assert all(q.startswith('SELECT ') or q in ('BEGIN','SET TRANSACTION READ ONLY') for q in sql)
    store.migrate.assert_not_called()
    connection.execute.return_value.fetchone.return_value=[None]
    # First SELECT 1 fails, without falling through to mutation or repair.
    with pytest.raises(RuntimeError): preflight.database_probe(store)
