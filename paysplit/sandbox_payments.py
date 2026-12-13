"""Provider-neutral sandbox boundary. No HePaid wire contract is assumed."""
from time import time
from typing import Protocol
import logging

from pydantic import ValidationError
from .domain import minor
from .store import Store
from .webhooks import EVENT, MAX_BODY, WebhookError, NormalizedEventProcessor
from .administration import audit

log = logging.getLogger(__name__)

class SandboxGateway(Protocol):
    # The concrete adapter must independently enforce test credentials and endpoint.
    sandbox: bool
    def authenticate_event(self, body: bytes, headers: tuple[tuple[str,str],...]) -> dict: ...
    def fetch_event_truth(self, event: dict) -> dict: ...
    def start_test_payin(self, collection_reference: str, amount_minor: int, idempotency_key: str) -> str: ...


class PaymentError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.status=status


SCHEMA = """CREATE TABLE IF NOT EXISTS sandbox_payin_requests(
 id TEXT PRIMARY KEY, admin_id TEXT NOT NULL REFERENCES administrators(id),
 user_id TEXT NOT NULL REFERENCES users(id),
 collection_reference TEXT NOT NULL REFERENCES collection_bindings(reference),
 amount_minor BIGINT NOT NULL CHECK(amount_minor BETWEEN 1 AND 100000000000000),
 state TEXT NOT NULL CHECK(state IN ('unknown','submitted')),
 provider_reference TEXT UNIQUE, created_at BIGINT NOT NULL,
 CHECK((state='unknown' AND provider_reference IS NULL) OR
       (state='submitted' AND provider_reference IS NOT NULL)))"""


class SandboxPayments:
    def __init__(self, store, gateway: SandboxGateway, *, clock=time):
        if getattr(gateway,'sandbox',False) is not True:
            raise ValueError('Sandbox gateway required')
        self.store,self.gateway,self.clock=store,gateway,clock
        self.processor=NormalizedEventProcessor(store,clock=clock)

    def migrate(self):
        with self.store.tx() as c:
            c.execute(SCHEMA)

    def receive(self,body,headers):
        if len(body)>MAX_BODY:
            raise WebhookError(413,'PAYLOAD_TOO_LARGE')
        try:
            notification=self.gateway.authenticate_event(body,headers)
            event=EVENT.validate_python(notification)
        except WebhookError:
            raise
        except (ValueError,ValidationError):
            raise WebhookError(422,'INVALID_PROVIDER_EVENT') from None
        except Exception:
            raise WebhookError(503,'PROVIDER_UNAVAILABLE') from None
        # Independent authenticated provider read, outside the ledger transaction.
        try:
            truth=EVENT.validate_python(self.gateway.fetch_event_truth(event.model_dump()))
        except Exception:
            raise WebhookError(503,'PROVIDER_VERIFICATION_UNAVAILABLE') from None
        if truth != event:
            raise WebhookError(409,'PROVIDER_EVIDENCE_MISMATCH')
        # The existing financial deduplication and posting happen atomically.
        return self.processor._apply_verified(event)

    def _admin(self,c,admin):
        if not c.execute('SELECT 1 FROM administrators WHERE id=? AND active=1',(admin,)).fetchone():
            raise PaymentError('ADMIN_REQUIRED',403)

    def _public(self,row):
        return {k:row[k] for k in ('id','user_id','amount_minor','state','provider_reference','created_at')}

    def get(self,admin,key):
        Store._identifier(key)
        with self.store.connect() as c:
            self._admin(c,admin)
            row=c.execute('SELECT * FROM sandbox_payin_requests WHERE id=? AND admin_id=?',(key,admin)).fetchone()
            if not row:
                raise PaymentError('NOT_FOUND',404)
            return self._public(row)

    def initiate(self,admin,user,key,amount):
        Store._identifier(key); Store._identifier(user); minor(amount)
        with self.store.tx() as c:
            self._admin(c,admin)
            old=c.execute('SELECT * FROM sandbox_payin_requests WHERE id=?',(key,)).fetchone()
            if old:
                if (old['admin_id'],old['user_id'],old['amount_minor'])!=(admin,user,amount):
                    raise PaymentError('IDEMPOTENCY_CONFLICT',409)
                return self._public(old)
            self.store._eligible(c,user)
            bindings=c.execute('SELECT reference FROM collection_bindings WHERE user_id=?',(user,)).fetchall()
            if len(bindings)!=1:
                raise PaymentError('COLLECTION_ACCOUNT_REQUIRED',409)
            ref=bindings[0]['reference']
            # Persist before touching the provider. Unknown means never blindly retry.
            c.execute("INSERT INTO sandbox_payin_requests VALUES (?,?,?,?,?,'unknown',NULL,?)",(key,admin,user,ref,amount,int(self.clock())))
            audit(c,'admin',admin,'sandbox_payin_requested',key)
        try:
            # Adapter must enforce provider idempotency and sandbox mode.
            remote=self.gateway.start_test_payin(ref,amount,key)
            Store._identifier(remote)
        except Exception:
            log.warning('sandbox_payin_outcome_unknown')
            return self.get(admin,key)
        with self.store.tx() as c:
            c.execute("UPDATE sandbox_payin_requests SET state='submitted',provider_reference=? WHERE id=? AND state='unknown'",(remote,key))
            audit(c,'system','sandbox_gateway','sandbox_payin_submitted',key)
        # Submitted is not received, settled or credited. Only verified events post money.
        return self.get(admin,key)
