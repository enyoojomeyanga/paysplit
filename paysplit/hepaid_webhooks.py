"""HePaid's documented signature verification and durable sandbox event intake.

Verified event intake; ledger posting remains disabled.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import json
import re
import time

from .webhooks import WebhookError

MAX_BODY=65536
RELEVANT=frozenset({
    'payment.succeeded','payment.failed','virtual_account.credited',
    'wallet.credited','transfer.succeeded','transfer.failed','transfer.reversed',
    'wallet.linked','wallet.link_declined','wallet.unlinked','refund.succeeded',
})
SCHEMA="""CREATE TABLE IF NOT EXISTS hepaid_inbox(
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    created_at TEXT NOT NULL,
    received_at BIGINT NOT NULL,
    payload TEXT,
    state TEXT NOT NULL CHECK(state IN ('pending_review','acknowledged')),
    CHECK((state='pending_review' AND payload IS NOT NULL) OR
          (state='acknowledged' AND payload IS NULL)))"""


def _pairs(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ValueError('duplicate key')
        result[k]=v
    return result


def _invalid_constant(_):
    raise ValueError('invalid constant')


def _header(headers,name):
    values=[v for k,v in headers if k.lower()==name]
    if len(values)!=1 or not isinstance(values[0],str):
        raise WebhookError(401,'SIGNATURE_INVALID')
    return values[0]


@dataclass(frozen=True)
class SignedEvent:
    event_id:str
    event_type:str
    created_at:str
    canonical:str
    fingerprint:str


class HePaidSignature:
    def __init__(self,secret,*,clock=time.time):
        if (not isinstance(secret,str) or not secret.startswith('whsec_')
            or len(secret)<=6 or not secret.isascii()
            or any(ord(ch)<33 or ord(ch)>126 for ch in secret)):
            raise ValueError('HEPAID_WEBHOOK_SECRET_REQUIRED')
        self._secret=secret.encode('ascii')
        self.clock=clock

    def verify(self,body,headers):
        if not isinstance(body,bytes) or len(body)>MAX_BODY:
            raise WebhookError(413,'PAYLOAD_TOO_LARGE')
        signature=_header(headers,'hepaid-signature')
        match=re.fullmatch(r't=([0-9]{1,12}),v1=([a-f0-9]{64})',signature)
        if not match:
            raise WebhookError(401,'SIGNATURE_INVALID')
        timestamp,provided=match.groups()
        expected=hmac.new(self._secret,timestamp.encode('ascii')+b'.'+body,hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected,provided) or abs(self.clock()-int(timestamp))>300:
            raise WebhookError(401,'SIGNATURE_INVALID')
        try:
            event=json.loads(body.decode('utf-8'),object_pairs_hook=_pairs,parse_constant=_invalid_constant)
            if not isinstance(event,dict) or set(event)!={'id','type','createdAt','mode','data'}:
                raise ValueError()
            eid,kind,created=event['id'],event['type'],event['createdAt']
            if not isinstance(eid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',eid):
                raise ValueError()
            if not isinstance(kind,str) or not re.fullmatch(r'[a-z][a-z0-9_.]{0,99}',kind):
                raise ValueError()
            if not isinstance(created,str) or len(created)>64 or datetime.fromisoformat(created).utcoffset() is None:
                raise ValueError()
            if not isinstance(event['data'],dict):
                raise ValueError()
            canonical=json.dumps(event,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)
        except (ValueError,TypeError,UnicodeError,OverflowError,RecursionError):
            raise WebhookError(422,'INVALID_PROVIDER_EVENT') from None
        if event['mode']!='Test':
            raise WebhookError(403,'SANDBOX_ONLY')
        if (_header(headers,'hepaid-event-id')!=eid
                or _header(headers,'hepaid-event-type')!=kind):
            raise WebhookError(409,'EVENT_HEADER_MISMATCH')
        return SignedEvent(eid,kind,created,canonical,hashlib.sha256(canonical.encode('utf-8')).hexdigest())


class HePaidInbox:
    def __init__(self,store,signature):
        self.store,self.signature=store,signature

    def migrate(self):
        with self.store.tx() as c:
            c.execute(SCHEMA)

    def receive(self,body,headers):
        event=self.signature.verify(body,headers)
        with self.store.tx() as c:
            previous=c.execute('SELECT fingerprint,state FROM hepaid_inbox WHERE event_id=?',(event.event_id,)).fetchone()
            if previous:
                if previous['fingerprint']!=event.fingerprint:
                    raise WebhookError(409,'EVENT_CONFLICT')
                return {'status':'duplicate','state':previous['state']}
            relevant=event.event_type in RELEVANT
            state='pending_review' if relevant else 'acknowledged'
            # Only relevant signed events retain payload; private DB, never logs or HTTP responses.
            c.execute('INSERT INTO hepaid_inbox VALUES (?,?,?,?,?,?,?)',
                (event.event_id,event.event_type,event.fingerprint,event.created_at,
                 int(self.signature.clock()),event.canonical if relevant else None,state))
            return {'status':'accepted','state':state}
