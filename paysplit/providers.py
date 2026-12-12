"""Provider ports. Contracts only: no vendor endpoints, credentials or live mode."""
from dataclasses import dataclass
from typing import Protocol, Literal
from .automation import Job, Outcome

class PaymentProvider(Protocol):
    def dispatch(self, job: Job) -> Outcome: ...
    def verify(self, job: Job) -> Outcome: ...

@dataclass(frozen=True)
class CollectionAccount:
    reference: str
    account_number: str
    bank_name: str
    account_name: str

class CollectionProvider(Protocol):
    def provision(self, customer_reference: str, idempotency_key: str) -> CollectionAccount: ...
    def start_test_payin(self, collection_reference: str, amount_minor: int, idempotency_key: str) -> str: ...

@dataclass(frozen=True)
class VerificationResult:
    reference: str
    identity: Literal['pending','approved','rejected','action_required']
    liveness: Literal['pending','approved','rejected','action_required']

    @property
    def status(self):
        states=(self.identity,self.liveness)
        if any(s not in ('pending','approved','rejected','action_required') for s in states):
            raise ValueError('UNRECOGNIZED_KYC_STATUS')
        if 'rejected' in states: return 'rejected'
        if 'action_required' in states: return 'action_required'
        return 'approved' if states==('approved','approved') else 'pending'

class VerificationProvider(Protocol):
    def start(self, customer_reference: str, method: Literal['BVN','NIN']) -> str: ...
    def get_status(self, reference: str) -> VerificationResult: ...
