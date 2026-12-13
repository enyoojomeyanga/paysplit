"""HePaid test contract from the supplied Get Started page.

This module deliberately does not authenticate HTTP requests or process webhooks:
the full authentication, request/response and signature specifications are required.
Hosted checkout is NOT a dedicated salary account or outbound transfer.
"""
from urllib.parse import urlsplit, quote
import re
from .domain import minor

TEST_BASE = 'https://hepaid-be-dev-14573850302.europe-west1.run.app/v1'
CHECKOUT_HOST = 'hepaid-checkout-dev-14573850302.europe-west1.run.app'
PAYMENT_EVENTS = frozenset({'payment.succeeded','payment.failed'})


def validate_test_secret(key):
    # The provided docs establish the test prefix, not the full secret-key grammar.
    # A matching prefix alone cannot prove the key is secret or valid.
    if not isinstance(key,str) or not key.startswith('hp_test_') or len(key)<=8 or not key.isascii() or any(ch.isspace() for ch in key):
        raise ValueError('HEPAID_TEST_KEY_REQUIRED')


def create_transaction_url():
    return TEST_BASE+'/transactions'


def verify_transaction_url(reference):
    if not isinstance(reference,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',reference):
        raise ValueError('INVALID_TRANSACTION_REFERENCE')
    return TEST_BASE+'/transactions/'+quote(reference,safe='')+'/verify'


def validate_checkout_url(value):
    if not isinstance(value,str) or len(value)>2048 or not value.isascii() or any(ch.isspace() or ord(ch)<32 for ch in value):
        raise ValueError('INVALID_HEPAID_CHECKOUT_URL')
    try:
        parsed=urlsplit(value)
        if (parsed.scheme!='https' or parsed.netloc!=CHECKOUT_HOST or
                parsed.query or parsed.fragment or
                not re.fullmatch(r'/pay/[A-Za-z0-9_-]+',parsed.path)):
            raise ValueError('INVALID_HEPAID_CHECKOUT_URL')
    except ValueError:
        raise ValueError('INVALID_HEPAID_CHECKOUT_URL') from None
    return value


def validate_amount_minor(value):
    minor(value)
    return value


def terminal_status(value):
    # Unknown status must not be interpreted as failure or success.
    return {'Succeeded':'succeeded','Failed':'failed'}.get(value) if isinstance(value,str) else None
