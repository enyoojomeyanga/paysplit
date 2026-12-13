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
from .hepaid_contract import (TEST_BASE, validate_test_secret, verify_transaction_url,
                              validate_amount_minor, validate_checkout_url)
from email_validator import validate_email, EmailNotValidError
from uuid import UUID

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

    @staticmethod
    def _reference(value):
        # Restrict leading dots to avoid ambiguous path normalization.
        if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_:-][A-Za-z0-9_.:-]{0,99}',value):
            raise ValueError('INVALID_PROVIDER_REFERENCE')
        return value

    @staticmethod
    def _customer(email,name,external_id=None):
        try:
            normalized=validate_email(email,check_deliverability=False).normalized
        except (EmailNotValidError,TypeError):
            raise ValueError('INVALID_CUSTOMER_EMAIL') from None
        if not isinstance(name,str) or not 1<=len(name.strip())<=100:
            raise ValueError('INVALID_CUSTOMER_NAME')
        result={'email':normalized,'name':name.strip()}
        if external_id is not None:
            result['externalId']=HePaidHTTP._reference(external_id)
        return result

    @staticmethod
    def _identity(method,number):
        if method not in ('BVN','NIN') or not isinstance(number,str) or not re.fullmatch(r'[0-9]{11}',number):
            raise ValueError('INVALID_IDENTITY')
        return {'type':{'BVN':'Bvn','NIN':'Nin'}[method],'number':number}

    @staticmethod
    def _page(page,page_size):
        if type(page) is not int or not 1<=page<=999999999 or type(page_size) is not int or not 1<=page_size<=100:
            raise ValueError('INVALID_PAGINATION')
        return '?'+urlencode({'page':page,'pageSize':page_size})

    @staticmethod
    def _bound(data,reference):
        if not isinstance(data,dict) or data.get('mode')!='Test' or data.get('currency')!='NGN' or data.get('reference')!=reference:
            raise HePaidError('provider_evidence_mismatch')
        return data

    def create_checkout(self,*,reference,amount_minor,email,name,idempotency_key,description=None):
        """Checkout only; deliberately not a salary receipt or admin pay-in."""
        reference=self._reference(reference)
        amount=validate_amount_minor(amount_minor)
        body={'reference':reference,'amount':amount,'currency':'NGN',
              'customer':self._customer(email,name),'channels':['Card','BankTransfer']}
        if description is not None:
            if not isinstance(description,str) or len(description)>500:
                raise ValueError('INVALID_DESCRIPTION')
            body['description']=description
        data=self._bound(self._request('POST',TEST_BASE+'/transactions',key=idempotency_key,body=body),reference)
        if data.get('status')!='Pending' or type(data.get('amount')) is not int or data['amount']!=amount:
            raise HePaidError('provider_evidence_mismatch')
        validate_checkout_url(data.get('checkoutUrl'))
        return data

    def _create_funding_account(self,kind,*,reference,email,name,external_id,method,number,idempotency_key):
        reference=self._reference(reference)
        if kind=='wallets':
            try:
                UUID(reference)
            except ValueError:
                pass
            else:
                raise ValueError('WALLET_REFERENCE_MUST_NOT_BE_UUID')
        external_id=self._reference(external_id)
        customer=self._customer(email,name,external_id)
        body={'reference':reference,'customer':customer,'currency':'NGN',
              'identity':self._identity(method,number)}
        # Do not send customer.phone: that may invite/link a HePaid personal wallet
        # and remove the application's withdrawal authority.
        data=self._bound(self._request('POST',TEST_BASE+'/'+kind,key=idempotency_key,body=body),reference)
        owner=data.get('customer')
        if not isinstance(owner,dict) or owner.get('externalId')!=external_id:
            raise HePaidError('provider_owner_mismatch')
        if data.get('status')!='Active':
            raise HePaidError('funding_account_not_active')
        funding=data if kind=='virtual-accounts' else data.get('fundingAccount')
        accounts=funding.get('accounts') if isinstance(funding,dict) else None
        if not isinstance(accounts,list) or not accounts or any(
            not isinstance(a,dict) or not isinstance(a.get('accountNumber'),str)
            or not re.fullmatch(r'[0-9]{10}',a['accountNumber'])
            or not all(isinstance(a.get(k),str) and a[k].strip() for k in ('bankName','accountName','bankCode'))
            for a in accounts):
            raise HePaidError('invalid_funding_account')
        return data

    def create_virtual_account(self,**kwargs):
        """Transport only. Caller must enforce KYC, consent and ownership."""
        return self._create_funding_account('virtual-accounts',**kwargs)

    def create_wallet(self,**kwargs):
        """Transport only. One provider wallet per customer/currency."""
        return self._create_funding_account('wallets',**kwargs)

    def virtual_account(self,reference):
        reference=self._reference(reference)
        return self._bound(self._request('GET',TEST_BASE+'/virtual-accounts/'+reference),reference)

    def wallet(self,reference):
        reference=self._reference(reference)
        return self._bound(self._request('GET',TEST_BASE+'/wallets/'+reference),reference)

    def virtual_accounts(self,page=1,page_size=25):
        return self._request('GET',TEST_BASE+'/virtual-accounts'+self._page(page,page_size))

    def wallets(self,page=1,page_size=25):
        return self._request('GET',TEST_BASE+'/wallets'+self._page(page,page_size))

    def account_credits(self,reference,page=1,page_size=25):
        return self._request('GET',TEST_BASE+'/virtual-accounts/'+self._reference(reference)+'/transactions'+self._page(page,page_size))

    def wallet_movements(self,reference,page=1,page_size=25):
        return self._request('GET',TEST_BASE+'/wallets/'+self._reference(reference)+'/transactions'+self._page(page,page_size))

    def wallet_credit(self,reference):
        return self._request('GET',TEST_BASE+'/wallet-credits/'+self._reference(reference))

    def wallet_credits(self,page=1,page_size=25):
        return self._request('GET',TEST_BASE+'/wallet-credits'+self._page(page,page_size))
