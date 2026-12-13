import pytest
from paysplit.hepaid_contract import (validate_test_secret,create_transaction_url,
    verify_transaction_url,validate_checkout_url,validate_amount_minor,terminal_status,TEST_BASE,CHECKOUT_HOST)

def test_documented_endpoints():
    assert create_transaction_url()==TEST_BASE+'/transactions'
    assert verify_transaction_url('salary_1')==TEST_BASE+'/transactions/salary_1/verify'

@pytest.mark.parametrize('reference',['../verify','a/b','a?b','https://evil.example',''])
def test_reference_cannot_change_endpoint(reference):
    with pytest.raises(ValueError): verify_transaction_url(reference)

def test_test_mode_guard():
    validate_test_secret('hp_test_sk_example_placeholder')
    for value in ('hp_live_sk_example','hp_test_pk_example','hp_test_sk_','hp_test_sk_a\n',''):
        with pytest.raises(ValueError): validate_test_secret(value)

def test_checkout_host():
    url='https://'+CHECKOUT_HOST+'/pay/test-token'
    assert validate_checkout_url(url)==url

@pytest.mark.parametrize('url',[
    'http://'+CHECKOUT_HOST+'/pay/token',
    'https://'+CHECKOUT_HOST+'.evil.example/pay/token',
    'https://'+CHECKOUT_HOST+'@evil.example/pay/token',
    'https://'+CHECKOUT_HOST+'/pay/../token',
    'https://'+CHECKOUT_HOST+'/pay/token?redirect=https://evil.example',
    'https://'+CHECKOUT_HOST+'/pay/token#fragment'])
def test_reject_untrusted_checkout(url):
    with pytest.raises(ValueError): validate_checkout_url(url)

def test_amount_and_terminal_status():
    assert validate_amount_minor(500000)==500000
    for value in (True,5.5,0,-1,99,10_000_000_001):
        with pytest.raises(Exception): validate_amount_minor(value)
    assert terminal_status('Succeeded')=='succeeded'
    assert terminal_status('Failed')=='failed'
    assert terminal_status('Pending') is None
