"""Read-only verification and exact fee arithmetic for HePaid test events.

Expectations must come from trusted persisted provisioning/dispatch records, never
from a webhook or customer request. This module does not post, reserve or dispatch.
"""
from dataclasses import dataclass
from datetime import datetime,timezone
from .hepaid_http import HePaidError

MAX_MINOR=10_000_000_000

def require(condition,code='provider_evidence_mismatch'):
    if not condition:
        raise HePaidError(code)

def obj(value):
    require(isinstance(value,dict),'invalid_evidence')
    return value

def text(value):
    require(isinstance(value,str) and bool(value.strip()) and len(value)<=255,'invalid_evidence')
    return value

def minor(value,*,positive=False):
    require(type(value) is int and (1 if positive else 0)<=value<=MAX_MINOR,'invalid_money')
    return value

def timestamp(value):
    require(isinstance(value,str) and len(value)<=64,'invalid_timestamp')
    try:
        parsed=datetime.fromisoformat(value)
        require(parsed.utcoffset() is not None,'invalid_timestamp')
        return parsed
    except (ValueError,OverflowError):
        raise HePaidError('invalid_timestamp') from None

@dataclass(frozen=True)
class AccountExpectation:
    kind:str
    reference:str
    provider_id:str
    customer_id:str
    product_id:str
    organization_id:str

@dataclass(frozen=True)
class TransferExpectation:
    reference:str
    amount_minor:int
    bank_code:str
    account_number:str
    account_name:str
    source_wallet:str|None
    product_id:str
    organization_id:str

@dataclass(frozen=True)
class CreditEvidence:
    reference:str
    provider_id:str
    account_reference:str
    gross_minor:int
    fee_minor:int
    available_credit_minor:int
    organization_fee_minor:int
    paid_at:str

@dataclass(frozen=True)
class TransferEvidence:
    reference:str
    provider_id:str
    status:str
    amount_minor:int
    fee_minor:int
    restored_minor:int
    retained_fee_minor:int
    stale_event:bool

def credit_amounts(kind,gross,fee,fee_paid_by=None):
    gross=minor(gross,positive=True)
    fee=minor(fee)
    if kind=='virtual':
        require(fee<=gross,'fee_exceeds_credit')
        return gross-fee,0
    require(kind=='wallet','invalid_account_kind')
    if fee_paid_by=='Recipient':
        require(fee<=gross,'fee_exceeds_credit')
        return gross-fee,0
    if fee_paid_by=='Organization':
        return gross,fee
    # Missing fee attribution is ambiguous, even when the current fee is zero.
    raise HePaidError('unknown_fee_payer')

def transfer_amounts(status,amount,fee):
    amount=minor(amount,positive=True)
    fee=minor(fee)
    if status in ('Pending','Processing'):
        return 0,0
    if status=='Succeeded':
        return 0,fee
    if status=='Failed':
        return amount+fee,0
    if status=='Reversed':
        return amount,fee
    raise HePaidError('unknown_transfer_status')

def scope(data,expected):
    require(data.get('mode')=='Test' and data.get('currency')=='NGN'
            and data.get('productId')==expected.product_id
            and data.get('organizationId')==expected.organization_id)
    require(bool(expected.product_id) and bool(expected.organization_id))

def account_matches(data,expected):
    data=obj(data)
    scope(data,expected)
    require(data.get('reference')==expected.reference
            and data.get('id')==expected.provider_id
            and obj(data.get('customer')).get('externalId')==expected.customer_id
            and data.get('status')=='Active')
    if expected.kind=='wallet':
        link=data.get('link')
        if link is not None:
            require(obj(link).get('status') in ('Declined','Ended'),
                    'wallet_withdrawal_authority_unconfirmed')
    return data

def credit_fields(data,expected):
    data=obj(data)
    scope(data,expected)
    require(data.get('status')=='Succeeded' and data.get('paymentMethod')=='BankTransfer')
    require(type(data.get('amountRefunded')) is int and data['amountRefunded']==0,
            'credit_refund_requires_review')
    if expected.kind=='virtual':
        require(data.get('source')=='VirtualAccount'
                and data.get('virtualAccountId')==expected.provider_id)
    elif expected.kind=='wallet':
        require(data.get('walletId')==expected.provider_id and data.get('source')!='Checkout')
    else:
        raise HePaidError('invalid_account_kind')
    gross=minor(data.get('amountPaid'),positive=True)
    fee=minor(data.get('fee'))
    net,organization_fee=credit_amounts(expected.kind,gross,fee,data.get('feePaidBy'))
    return (text(data.get('reference')),text(data.get('id')),gross,fee,net,
            organization_fee,timestamp(data.get('paidAt')))

def review_credit(client,event,expected):
    event=obj(event)
    require(event.get('mode')=='Test')
    require(expected.kind in ('virtual','wallet'),'invalid_account_kind')
    kind,field=('virtual_account.credited','virtualAccount') if expected.kind=='virtual' else ('wallet.credited','wallet')
    require(event.get('type')==kind)
    data=obj(event.get('data'))
    account_matches(data.get(field),expected)
    signed=credit_fields(data.get('transaction'),expected)
    current=client.virtual_account(expected.reference) if expected.kind=='virtual' else client.wallet(expected.reference)
    account_matches(current,expected)
    verified=credit_fields(client.verify(signed[0]),expected)
    require(signed==verified)
    ref,pid,gross,fee,net,org_fee,paid_at=verified
    return CreditEvidence(ref,pid,expected.reference,gross,fee,net,org_fee,paid_at.astimezone(timezone.utc).isoformat())

EVENT_STATUS={'transfer.succeeded':'Succeeded','transfer.failed':'Failed','transfer.reversed':'Reversed'}

def transfer_fields(data,expected):
    data=obj(data)
    scope(data,expected)
    amount=minor(data.get('amount'),positive=True)
    fee=minor(data.get('fee'))
    recipient=obj(data.get('recipient'))
    require(data.get('reference')==expected.reference
            and amount==minor(expected.amount_minor,positive=True)
            and data.get('sourceWallet')==expected.source_wallet
            and recipient.get('bankCode')==expected.bank_code
            and recipient.get('accountNumber')==expected.account_number
            and recipient.get('accountName')==expected.account_name)
    status=text(data.get('status'))
    restored,retained=transfer_amounts(status,amount,fee)
    return (text(data.get('id')),status,amount,fee,restored,retained)

def review_transfer(client,event,expected):
    event=obj(event)
    require(event.get('mode')=='Test' and event.get('type') in EVENT_STATUS)
    signed=transfer_fields(event.get('data'),expected)
    require(signed[1]==EVENT_STATUS[event['type']])
    current=transfer_fields(client.transfer(expected.reference),expected)
    require(signed[0]==current[0] and signed[2:4]==current[2:4])
    # A success notification can arrive after a reversal. Use current state,
    # not the old notification. Other disagreements need investigation.
    stale=signed[1]!=current[1]
    require(not stale or (signed[1]=='Succeeded' and current[1]=='Reversed'),
            'transfer_status_conflict')
    pid,status,amount,fee,restored,retained=current
    return TransferEvidence(expected.reference,pid,status,amount,fee,restored,retained,stale)


def review_inbox(store,client,event_id,expected):
    """Read persisted authenticated event; never modify financial records.

    Trusted operator/service supplies expected binding from provisioning/dispatch.
    A review result is evidence, not an authorization or a completed posting.
    """
    import json
    import hashlib
    with store.connect() as c:
        row=c.execute('SELECT * FROM hepaid_inbox WHERE event_id=?',(event_id,)).fetchone()
    require(row is not None and row['state']=='pending_review' and isinstance(row['payload'],str),
            'event_not_available')
    require(hashlib.sha256(row['payload'].encode('utf-8')).hexdigest()==row['fingerprint'],
            'stored_event_integrity_error')
    event=obj(json.loads(row['payload']))
    require(event.get('id')==event_id and event.get('type')==row['event_type'])
    if isinstance(expected,AccountExpectation):
        return review_credit(client,event,expected)
    if isinstance(expected,TransferExpectation):
        return review_transfer(client,event,expected)
    raise HePaidError('trusted_expectation_required')


def review_api_credit(client,movement,expected):
    """Reconcile a provider statement TopUp with independent gateway evidence.

    Never derive the owner from the movement. Statement movement ID and payment
    transaction ID are separate; the transaction reference is their join key.
    """
    require(expected.kind=='wallet')
    movement=obj(movement)
    require(movement.get('type')=='TopUp','unsupported_movement')
    ref=text(movement.get('reference'))
    # The current documented wallet source must match explicitly, not merely
    # differ from Checkout. Unknown source contracts require provider review.
    data=obj(client.verify(ref))
    require(data.get('source')=='Wallet','unknown_wallet_payment_source')
    verified=credit_fields(data,expected)
    transaction_ref,pid,gross,fee,net,org_fee,paid_at=verified
    require(ref==transaction_ref and minor(movement.get('amount'))==net
            and minor(movement.get('fee'))==fee,'statement_payment_mismatch')
    timestamp(movement.get('createdAt'))
    return CreditEvidence(ref,pid,expected.reference,gross,fee,net,org_fee,
                          paid_at.astimezone(timezone.utc).isoformat())


def review_api_transfer(client,expected):
    pid,status,amount,fee,restored,retained=transfer_fields(client.transfer(expected.reference),expected)
    return TransferEvidence(expected.reference,pid,status,amount,fee,restored,retained,False)
