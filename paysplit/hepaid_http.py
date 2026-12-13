"""Sandbox-only HePaid HTTP transport, based on API reference introduction.

Documented checkout, virtual-account and wallet requests only; no payouts or webhook authentication.
Returned data is raw provider evidence, not permission to post to a ledger.
"""
import json
import os
import re
import ssl
from urllib.error import HTTPError, URLError
from urllib.request import (Request, build_opener, HTTPRedirectHandler,
                            HTTPSHandler, ProxyHandler)
from uuid import uuid4
from urllib.parse import urlencode
from .hepaid_contract import TEST_BASE, validate_test_secret, verify_transaction_url

MAX_RESPONSE = 1024 * 1024

class HePaidError(Exception):
    def __init__(self, code, status=None):
        super().__init__(code)
        self.code, self.status = code, status

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def _unique(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError('duplicate JSON field')
        result[key]=value
    return result

def _bad_constant(value):
    raise ValueError('nonfinite JSON constant')

def _decode(raw, status):
    if len(raw)>MAX_RESPONSE:
        raise HePaidError('response_too_large',status)
    try:
        value=json.loads(raw.decode('utf-8'),object_pairs_hook=_unique,parse_constant=_bad_constant)
        if not isinstance(value,dict) or set(value)!={'success','data','error'} or type(value['success']) is not bool:
            raise ValueError()
        if value['success'] is True and 200<=status<300 and value['error'] is None and value['data'] is not None:
            return value['data']
        if value['success'] is False and status>=400 and value['data'] is None and isinstance(value['error'],dict):
            code=value['error'].get('code')
            if not isinstance(code,str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,79}',code):
                raise ValueError()
            # Only documented code, never provider messages/details that could contain PII.
            raise HePaidError(code,status)
        raise ValueError()
    except (ValueError,UnicodeError,RecursionError):
        raise HePaidError('invalid_provider_response',status) from None

class HePaidHTTP:
    def __init__(self, secret, *, timeout=10):
        validate_test_secret(secret)
        if not 0<timeout<=30:
            raise ValueError('Invalid timeout')
        self._secret=secret
        self._timeout=timeout
        self._opener=build_opener(ProxyHandler({}),NoRedirect(),
            HTTPSHandler(context=ssl.create_default_context()))

    @classmethod
    def from_env(cls):
        return cls(os.environ['HEPAID_TEST_SECRET_KEY'])

    def _request(self, method, url, *, key=None, body=None):
        # Only the fixed, documented sandbox host and routes are reachable.
        if not url.startswith(TEST_BASE+'/'):
            raise ValueError('Sandbox URL required')
        path=url[len(TEST_BASE):]
        ref=r'[A-Za-z0-9_:-][A-Za-z0-9_.:-]{0,99}'
        query=r'\?page=[1-9][0-9]{0,8}&pageSize=(?:[1-9]|[1-9][0-9]|100)'
        read=(path=='/product' or
              re.fullmatch(r'/transactions/'+ref,path) or
              re.fullmatch(r'/(?:virtual-accounts|wallets|wallet-credits)/'+ref,path) or
              re.fullmatch(r'/(?:virtual-accounts|wallets|wallet-credits)'+query,path) or
              re.fullmatch(r'/(?:virtual-accounts|wallets)/'+ref+r'/transactions'+query,path))
        verify=bool(re.fullmatch(r'/transactions/'+ref+r'/verify',path))
        create=path in ('/transactions','/virtual-accounts','/wallets')
        if method=='GET':
            if not read or key is not None or body is not None:
                raise ValueError('Unsupported read')
        elif method=='POST':
            if not (verify and body is None or create and isinstance(body,dict)):
                raise ValueError('Unsupported write')
            if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,255}',key):
                raise ValueError('Invalid idempotency key')
        else:
            raise ValueError('Unsupported method')
        headers={'Authorization':'Bearer '+self._secret,'Accept':'application/json'}
        if key:
            headers['Idempotency-Key']=key
        payload=None
        if body is not None:
            headers['Content-Type']='application/json'
            payload=json.dumps(body,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')
        elif method=='POST':
            payload=b''
        req=Request(url,headers=headers,method=method,data=payload)
        try:
            with self._opener.open(req,timeout=self._timeout) as response:
                return _decode(response.read(MAX_RESPONSE+1),response.status)
        except HTTPError as exc:
            try:
                if 300<=exc.code<400:
                    raise HePaidError('redirect_blocked',exc.code)
                return _decode(exc.read(MAX_RESPONSE+1),exc.code)
            finally:
                exc.close()
        except (URLError,TimeoutError,OSError):
            raise HePaidError('transport_outcome_unknown') from None

    def product(self):
        """Identify the product behind the test key. Raw envelope data."""
        return self._request('GET',TEST_BASE+'/product')

    def transaction(self,reference):
        return self._request('GET',verify_transaction_url(reference).removesuffix('/verify'))

    def verify(self,reference):
        # A new key for every independent query prevents cached stale status.
        # No ledger posting is performed by this transport.
        return self._request('POST',verify_transaction_url(reference),key=uuid4().hex)
