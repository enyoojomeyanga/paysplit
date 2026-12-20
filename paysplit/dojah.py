"""Dojah sandbox-only EasyOnboard transport; no local biometric capture."""
import json
import logging
import os
import re
import ssl
from urllib.request import Request, build_opener, HTTPSHandler, ProxyHandler
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from .hepaid_http import NoRedirect, _unique, _bad_constant

BASE='https://sandbox.dojah.io/api/v1/kyc/verification'
MAX_BODY=1024*1024
MAX_RESULT_BODY=4*1024*1024
logger=logging.getLogger(__name__)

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

    def _request(self,url,body=None,*,max_body=MAX_BODY):
        req=Request(url,method='POST' if body is not None else 'GET',
                    headers={'Authorization':self._secret,'AppId':self._app,'Accept':'application/json',
                             'Content-Type':'application/json','User-Agent':'PaySplit/1.0'},
                    data=json.dumps(body,separators=(',',':')).encode() if body is not None else None)
        try:
            with self._opener.open(req,timeout=30) as response:
                raw=response.read(max_body+1)
                if len(raw)>max_body: raise KYCProviderError('RESPONSE_TOO_LARGE')
                value=json.loads(raw.decode('utf-8'),object_pairs_hook=_unique,parse_constant=_bad_constant)
                if not isinstance(value,dict): raise ValueError()
                return value
        except HTTPError as exc:
            # Only the HTTP status is safe to log, never the URL, headers or body.
            logger.warning('dojah_http_failure status=%d',exc.code)
            raise KYCProviderError('PROVIDER_UNAVAILABLE') from None
        except (URLError,OSError,ValueError,UnicodeError,RecursionError):
            logger.warning('dojah_transport_or_response_failure')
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
        payload=self._request(BASE+'?'+urlencode({'reference_id':token(reference,10)}),max_body=MAX_RESULT_BODY)
        try:
            return verification_record(payload,reference)
        except KYCProviderError:
            logger.warning('dojah_verification_record_mismatch_or_invalid_shape')
            raise

def verification_record(payload,reference):
    """Accept only an intact, unambiguous record bound to the requested reference.

    The documented EasyOnboard response is flat, but the sandbox may return
    an entity envelope. Never merge evidence from different response levels or
    treat an envelope's success as verification approval.
    """
    if not isinstance(payload,dict):
        raise KYCProviderError('INVALID_PROVIDER_RESPONSE')
    entity=payload.get('entity')
    containers=[(payload,())]
    if isinstance(entity,dict):
        containers.append((entity,(payload,)))
        nested=entity.get('data')
        if isinstance(nested,dict): containers.append((nested,(payload,entity)))
    for obj,_ in containers:
        if 'reference_id' in obj and obj['reference_id']!=reference:
            raise KYCProviderError('REFERENCE_MISMATCH')
    candidates=[(obj,parents) for obj,parents in containers
                if obj.get('reference_id')==reference and 'verification_status' in obj]
    if len(candidates)!=1:
        raise KYCProviderError('INVALID_PROVIDER_RESPONSE')
    record,parents=candidates[0]
    if any(parent.get('status') is False for parent in parents):
        raise KYCProviderError('INVALID_PROVIDER_RESPONSE')
    return record

def government_identity(record,method):
    """Return the intact selected government identity, or None if ambiguous.

    EasyOnboard can embed the government lookup's own entity envelope.
    Never combine fields from the envelope and the identity within it.
    """
    if method not in ('BVN','NIN') or not isinstance(record,dict): return None
    data=record.get('data')
    if not isinstance(data,dict): return None
    govt=data.get('government_data')
    if not isinstance(govt,dict) or govt.get('status') is not True: return None
    lookup=govt.get('data')
    if not isinstance(lookup,dict): return None
    person=lookup.get(method.lower())
    if not isinstance(person,dict): return None
    if 'entity' in person:
        # Only the known lookup envelope is supported. Mixed or conflicting
        # identity evidence and unsuccessful envelopes must fail closed.
        if set(person)-{'entity','status','message'}: return None
        if person.get('status',True) is not True: return None
        person=person['entity']
    if (not isinstance(person,dict) or 'entity' in person
        or person.get('status',True) is not True
        or any(not isinstance(person.get(k),str) or not person[k].strip()
               for k in ('first_name','last_name'))): return None
    return person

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
    selfie=data.get('selfie')
    if (record.get('status') is not True or record.get('id_type')!=method
        or record.get('verification_type')!=method or record.get('verification_mode')!='LIVENESS'
        or government_identity(record,method) is None
        or not isinstance(selfie,dict) or selfie.get('status') is not True):
        return 'action_required'
    return 'approved'
