"""Synthetic local contract only; NOT Paystack/Dojah or a production webhook."""
import hashlib
import hmac
import json
import re
from time import time
from datetime import datetime, timezone, timedelta
from typing import Annotated, Literal
from uuid import uuid4
from pydantic import BaseModel, ConfigDict, Field, ValidationError, TypeAdapter
from .domain import DomainError, MAX_MINOR
from .store import Store

MAX_BODY=16384
Identifier=Annotated[str,Field(pattern=r'^[A-Za-z0-9_-]{1,100}$')]
Amount=Annotated[int,Field(strict=True,ge=1,le=MAX_MINOR)]
class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
class SalaryData(Strict):
    reference: Identifier
    collection_reference: Identifier
    amount_minor: Amount
    currency: Literal['NGN']
    status: Literal['confirmed']
    confirmed_at: Annotated[str,Field(pattern=r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')]
class PayoutData(Strict):
    idempotency_key: Identifier
    recipient_reference: Identifier
    reference: Identifier
    amount_minor: Amount
    currency: Literal['NGN']
    status: Literal['pending','settled','failed']
class SalaryEvent(Strict):
    event_id: Identifier
    event_type: Literal['salary.confirmed']
    data: SalaryData
class PayoutEvent(Strict):
    event_id: Identifier
    event_type: Literal['payout.updated']
    data: PayoutData
EVENT=TypeAdapter(Annotated[SalaryEvent|PayoutEvent,Field(discriminator='event_type')])

class WebhookError(Exception):
    def __init__(self,status,code): self.status=status; self.code=code; super().__init__(code)

def sign(secret: bytes, timestamp: str, body: bytes):
    return hmac.new(secret,timestamp.encode('ascii')+b'.'+body,hashlib.sha256).hexdigest()

def _unique_pairs(pairs):
    result={}
    for k,v in pairs:
        if k in result: raise ValueError('duplicate key')
        result[k]=v
    return result

def _no_constant(value): raise ValueError('invalid constant')

def cycle_for(value,now):
    try: dt=datetime.strptime(value,'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    except ValueError: raise WebhookError(422,'INVALID_CONFIRMATION_TIME') from None
    if dt.timestamp()>now+300: raise WebhookError(422,'FUTURE_CONFIRMATION')
    # Nigeria is UTC+1 year-round; expected salary dates do not trigger execution.
    return dt.astimezone(timezone(timedelta(hours=1))).strftime('%Y-%m')

class NormalizedEventProcessor:
    """Internal ledger application only. Call only after provider authentication and verification."""
    def __init__(self,store: Store,*,clock=time):
        self.store=store; self.clock=clock

    def _apply_verified(self,event):
        now=int(self.clock())
        fingerprint=hashlib.sha256(json.dumps(event.model_dump(),sort_keys=True,separators=(',',':')).encode()).hexdigest()
        with self.store.tx() as c:
            old=c.execute('SELECT * FROM webhook_events WHERE event_id=?',(event.event_id,)).fetchone()
            if old:
                if old['fingerprint']!=fingerprint: raise WebhookError(409,'EVENT_CONFLICT')
                return {'status':'duplicate','effect':old['effect']}
            effect=self._salary(c,event.data,now) if isinstance(event,SalaryEvent) else self._payout(c,event.data,event.event_id)
            c.execute('INSERT INTO webhook_events VALUES (?,?,?,?,?)',(event.event_id,event.event_type,fingerprint,now,effect))
            return {'status':'accepted','effect':effect}

    def _salary(self,c,data,now):
        binding=c.execute('SELECT user_id FROM collection_bindings WHERE reference=?',(data.collection_reference,)).fetchone()
        if not binding: raise WebhookError(409,'UNKNOWN_COLLECTION')
        cycle=cycle_for(data.confirmed_at,now); user=binding['user_id']
        old=c.execute('SELECT p.collection_reference,s.* FROM provider_receipts p JOIN salary_receipts s ON s.id=p.receipt_id WHERE p.reference=?',(data.reference,)).fetchone()
        if old:
            if (old['collection_reference'],old['user_id'],old['amount'],old['cycle'])!=(data.collection_reference,user,data.amount_minor,cycle):
                raise WebhookError(409,'RECEIPT_CONFLICT')
            return 'receipt_already_posted'
        # A verified incoming credit must be accounted for even if eligibility is later revoked.
        # Scheduler and run start independently gate disbursement.
        receipt='webhook-'+uuid4().hex
        c.execute('INSERT INTO salary_receipts VALUES (?,?,?,?)',(receipt,user,cycle,data.amount_minor))
        self.store._post(c,'receipt:'+receipt,'clearing','salary:'+user,data.amount_minor)
        c.execute('INSERT INTO provider_receipts VALUES (?,?,?)',(data.reference,receipt,data.collection_reference))
        return 'receipt_posted'

    def _payout(self,c,data,event_id):
        row=c.execute('''SELECT p.*,a.requested,b.reference AS recipient FROM payout_jobs p JOIN allocations a ON a.id=p.id
          LEFT JOIN recipient_bindings b ON b.destination_id=a.destination_id WHERE p.idempotency_key=?''',(data.idempotency_key,)).fetchone()
        if not row or row['recipient']!=data.recipient_reference or row['requested']!=data.amount_minor:
            raise WebhookError(409,'PAYOUT_BINDING_MISMATCH')
        if not c.execute("SELECT 1 FROM dispatch_attempts WHERE job_id=? AND mode='dispatch'",(row['id'],)).fetchone():
            raise WebhookError(409,'PAYOUT_NOT_DISPATCHED')
        if row['provider_ref'] and row['provider_ref']!=data.reference: raise WebhookError(409,'PAYOUT_REFERENCE_CONFLICT')
        if row['status'] in ('settled','failed'):
            if data.status=='pending': return 'stale_pending_ignored'
            if row['status']!=data.status: raise WebhookError(409,'TERMINAL_OUTCOME_CONFLICT')
            return 'outcome_already_posted'
        # Bind reference before applying outcome (including failure); uniqueness is DB-enforced.
        c.execute('UPDATE payout_jobs SET provider_ref=? WHERE id=?',(data.reference,row['id']))
        # Namespaced hash avoids collisions with other outcome-event identifiers.
        outcome_id='wh-'+hashlib.sha256(event_id.encode()).hexdigest()
        status='unknown' if data.status=='pending' else data.status
        try: self.store._record_outcome(c,row['id'],outcome_id,status,data.reference)
        except DomainError as exc: raise WebhookError(409,str(exc)) from None
        return 'verification_required' if status=='unknown' else 'outcome_posted'


class LocalWebhook(NormalizedEventProcessor):
    def __init__(self,store: Store,secret: bytes,*,clock=time):
        if not isinstance(secret,bytes) or len(secret)<32: raise ValueError('local secret must be >=32 bytes')
        super().__init__(store,clock=clock); self._secret=secret

    def bind_collection(self,user_id,reference):
        self.store._identifier(reference)
        with self.store.tx() as c:
            self.store._eligible(c,user_id)
            c.execute('INSERT INTO collection_bindings VALUES (?,?)',(reference,user_id))

    def bind_recipient(self,user_id,destination_id,reference):
        self.store._identifier(reference)
        with self.store.tx() as c:
            self.store._one(c,"SELECT id FROM destinations WHERE id=? AND user_id=? AND kind='beneficiary'",(destination_id,user_id))
            c.execute('INSERT INTO recipient_bindings VALUES (?,?)',(reference,destination_id))

    def ingest(self,body: bytes,timestamp: str,signature: str):
        now=int(self.clock())
        if len(body)>MAX_BODY: raise WebhookError(413,'PAYLOAD_TOO_LARGE')
        if not re.fullmatch(r'[0-9]{1,12}',timestamp or '') or not re.fullmatch(r'[a-f0-9]{64}',signature or ''):
            raise WebhookError(401,'SIGNATURE_INVALID')
        if abs(now-int(timestamp))>300 or not hmac.compare_digest(sign(self._secret,timestamp,body),signature):
            raise WebhookError(401,'SIGNATURE_INVALID')
        try: payload=json.loads(body.decode('utf-8'),object_pairs_hook=_unique_pairs,parse_constant=_no_constant)
        except (ValueError,UnicodeError,RecursionError): raise WebhookError(400,'MALFORMED_PAYLOAD') from None
        try: event=EVENT.validate_python(payload)
        except ValidationError: raise WebhookError(422,'SCHEMA_INVALID') from None
        return self._apply_verified(event)
