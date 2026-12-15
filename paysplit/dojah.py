"""Dojah sandbox-only EasyOnboard transport; no local biometric capture."""
import json
import os
import re
import ssl
from urllib.request import Request, build_opener, HTTPSHandler, ProxyHandler
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from .hepaid_http import NoRedirect, _unique, _bad_constant

BASE='https://sandbox.dojah.io/api/v1/kyc/verification'
MAX_BODY=1024*1024

class KYCProviderError(Exception):
    pass

def token(value,min_length=1):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{'+str(min_length)+r',120}',value):
        raise KYCProviderError('INVALID_PROVIDER_REFERENCE')
    return value

class DojahSandbox:
    def __init__(self,app_id,secret,widget_id):
        self._app=token(app_id)
        self._widget=token(widget_id)
        if not isinstance(secret,str) or not 8<=len(secret)<=512 or any(ord(x)<33 or ord(x)>126 for x in secret):
            raise ValueError('Invalid secret')
        self._secret=secret
        self._opener=build_opener(ProxyHandler({}),NoRedirect(),HTTPSHandler(context=ssl.create_default_context()))

    @classmethod
    def from_env(cls):
        return cls(os.environ['DOJAH_SANDBOX_APP_ID'],os.environ['DOJAH_SANDBOX_SECRET_KEY'],os.environ['DOJAH_SANDBOX_WIDGET_ID'])

    def _request(self,url,body=None):
        req=Request(url,method='POST' if body is not None else 'GET',
                    headers={'Authorization':self._secret,'AppId':self._app,'Accept':'application/json',
                             'Content-Type':'application/json','User-Agent':'PaySplit/1.0'},
                    data=json.dumps(body,separators=(',',':')).encode() if body is not None else None)
        try:
            with self._opener.open(req,timeout=30) as response:
                raw=response.read(MAX_BODY+1)
                if len(raw)>MAX_BODY: raise KYCProviderError('RESPONSE_TOO_LARGE')
                value=json.loads(raw.decode('utf-8'),object_pairs_hook=_unique,parse_constant=_bad_constant)
                if not isinstance(value,dict): raise ValueError()
                return value
        except (HTTPError,URLError,OSError,ValueError,UnicodeError,RecursionError):
            raise KYCProviderError('PROVIDER_UNAVAILABLE') from None

    def initiate(self,user,method,first,last):
        if method not in ('BVN','NIN'): raise ValueError('Unsupported ID type')
        result=self._request(BASE+'/initiate',{'widget_id':self._widget,
            'type':method.lower()+'_with_selfie','first_name':first,'last_name':last,
            'metadata':{'customer_id':user}})
        entity=result.get('entity')
        if not isinstance(entity,dict): raise KYCProviderError('INVALID_PROVIDER_RESPONSE')
        return token(entity.get('reference_id'),10),token(entity.get('ucode'))

    def result(self,reference):
        return self._request(BASE+'?'+urlencode({'reference_id':token(reference,10)}))

def evaluate(record,reference,method):
    """Only explicit success for both independent checks unlocks eligibility."""
    if not isinstance(record,dict) or record.get('reference_id')!=reference:
        raise KYCProviderError('REFERENCE_MISMATCH')
    status=record.get('verification_status')
    if status=='Ongoing': return 'in_progress'
    if status=='Pending': return 'pending_review'
    if status=='Failed': return 'rejected'
    if status=='Abandoned': return 'action_required'
    if status!='Completed': return 'pending_review'
    data=record.get('data')
    if not isinstance(data,dict): return 'action_required'
    govt=data.get('government_data')
    selfie=data.get('selfie')
    if (record.get('status') is not True or record.get('id_type')!=method
        or record.get('verification_type')!=method or record.get('verification_mode')!='LIVENESS'
        or not isinstance(govt,dict) or govt.get('status') is not True
        or not isinstance(govt.get('data'),dict) or not isinstance(govt['data'].get(method.lower()),dict)
        or not govt['data'][method.lower()]
        or not isinstance(selfie,dict) or selfie.get('status') is not True):
        return 'action_required'
    return 'approved'
