"""Configuration checks must fail closed, without making provider requests."""
import pytest
from paysplit.sandbox import REQUIRED,check_configuration

@pytest.fixture
def configured(monkeypatch):
    for key in REQUIRED: monkeypatch.setenv(key,'fixture-placeholder')
    for key in ('PAYSPLIT_LOCAL_ONLY','PAYSPLIT_DEV_TOKENS'): monkeypatch.delenv(key,raising=False)
    for key,value in {'PAYSPLIT_AUTH_MODE':'smtp','PAYSPLIT_WALLET_SANDBOX':'1',
        'HEPAID_TEST_SECRET_KEY':'hp_test_sk_fixture','HEPAID_WEBHOOK_SECRET':'whsec_fixture',
        'SMTP_PORT':'587','SMTP_TLS_MODE':'starttls'}.items():
        monkeypatch.setenv(key,value)

def test_valid_sandbox_configuration(configured):
    check_configuration()

@pytest.mark.parametrize('key,value',[
    ('PAYSPLIT_WALLET_SANDBOX','0'),('PAYSPLIT_AUTH_MODE','fixture'),
    ('PAYSPLIT_LOCAL_ONLY','1'),('PAYSPLIT_DEV_TOKENS','fixture'),
    ('HEPAID_TEST_SECRET_KEY','hp_live_sk_fixture'),('HEPAID_WEBHOOK_SECRET','invalid'),
    ('SMTP_TLS_MODE','plain'),('SMTP_PORT','0'),('SMTP_PORT','invalid')])
def test_reject_unsafe_configuration(configured,monkeypatch,key,value):
    monkeypatch.setenv(key,value)
    with pytest.raises(ValueError): check_configuration()

def test_missing_credentials_report_names_only(configured,monkeypatch):
    monkeypatch.delenv('DATABASE_URL')
    monkeypatch.setenv('SMTP_PASSWORD','')
    with pytest.raises(ValueError,match='Missing settings: DATABASE_URL, SMTP_PASSWORD'):
        check_configuration()
