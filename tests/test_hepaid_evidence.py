from dataclasses import replace
from unittest.mock import Mock
import pytest
from paysplit.hepaid_evidence import (AccountExpectation,TransferExpectation,credit_amounts,
    transfer_amounts,review_credit,review_transfer,review_inbox)
from paysplit.hepaid_http import HePaidError

A=AccountExpectation('virtual','salary-1','provider-1','user-1','product-1','org-1')
T=TransferExpectation('payout-1',150000,'058','0000000001','Sandbox Recipient',
                      None,'product-1','org-1')

def account(a=A):
    return dict(id=a.provider_id,reference=a.reference,mode='Test',currency='NGN',
        productId=a.product_id,organizationId=a.organization_id,status='Active',
        customer={'externalId':a.customer_id})

def credit(a=A,**changes):
    return dict(reference='credit-1',id='transaction-1',mode='Test',currency='NGN',
        productId=a.product_id,organizationId=a.organization_id,status='Succeeded',
        paymentMethod='BankTransfer',amountPaid=250000,fee=3750,amountRefunded=0,
        paidAt='2026-12-10T12:00:00+00:00',source='VirtualAccount' if a.kind=='virtual' else 'Wallet',
        virtualAccountId=a.provider_id if a.kind=='virtual' else None,
        walletId=a.provider_id if a.kind=='wallet' else None,**changes)

def incoming(a=A):
    transaction=credit(a)
    if a.kind=='wallet': transaction['feePaidBy']='Recipient'
    event={'type':'virtual_account.credited' if a.kind=='virtual' else 'wallet.credited',
        'mode':'Test','data':{'transaction':transaction,
            'virtualAccount' if a.kind=='virtual' else 'wallet':account(a)}}
    client=Mock()
    client.verify.return_value=transaction.copy()
    client.virtual_account.return_value=account(a)
    client.wallet.return_value=account(a)
    return client,event

def transfer(status='Succeeded',**changes):
    return dict(reference=T.reference,id='transfer-1',mode='Test',currency='NGN',
        productId=T.product_id,organizationId=T.organization_id,status=status,
        amount=T.amount_minor,fee=2500,sourceWallet=T.source_wallet,
        recipient={'bankCode':T.bank_code,'accountNumber':T.account_number,'accountName':T.account_name}) | changes

@pytest.mark.parametrize('kind,payer,expected',[
    ('virtual',None,(246250,0)),('wallet','Recipient',(246250,0)),
    ('wallet','Organization',(250000,3750))])
def test_credit_fee(kind,payer,expected):
    assert credit_amounts(kind,250000,3750,payer)==expected

@pytest.mark.parametrize('gross,fee,payer',[(True,0,'Recipient'),(100,101,'Recipient'),
    (100,-1,'Recipient'),(100,0,None),(100,2.5,'Organization')])
def test_invalid_credit_fees(gross,fee,payer):
    with pytest.raises(HePaidError): credit_amounts('wallet',gross,fee,payer)

@pytest.mark.parametrize('status,expected',[
    ('Pending',(0,0)),('Processing',(0,0)),('Succeeded',(0,2500)),
    ('Failed',(152500,0)),('Reversed',(150000,2500))])
def test_transfer_fee_accounting(status,expected):
    assert transfer_amounts(status,150000,2500)==expected

def test_credit_independent_verification():
    c,e=incoming()
    result=review_credit(c,e,A)
    assert result.available_credit_minor==246250
    assert result.gross_minor==250000
    c.verify.assert_called_once_with('credit-1')
    c.virtual_account.assert_called_once_with('salary-1')

@pytest.mark.parametrize('change',[{'mode':'Live'},{'amountPaid':250001},
    {'fee':1},{'amountRefunded':1},{'virtualAccountId':'other'},
    {'currency':'USD'},{'productId':'other'},{'status':'Pending'},
    {'paidAt':'2026-12-10T12:00:00'},{'paymentMethod':'Card'}])
def test_credit_evidence_disagreement(change):
    c,e=incoming()
    c.verify.return_value.update(change)
    with pytest.raises(HePaidError): review_credit(c,e,A)

def test_current_account_owner_must_match():
    c,e=incoming()
    c.virtual_account.return_value['customer']={'externalId':'other'}
    with pytest.raises(HePaidError): review_credit(c,e,A)
    c.verify.assert_not_called()

def test_wallet_payer_and_authority():
    a=replace(A,kind='wallet')
    c,e=incoming(a)
    e['data']['transaction']['feePaidBy']='Organization'
    c.verify.return_value['feePaidBy']='Organization'
    assert review_credit(c,e,a).available_credit_minor==250000
    c.wallet.return_value['link']={'status':'Active'}
    with pytest.raises(HePaidError,match='wallet_withdrawal_authority_unconfirmed'):
        review_credit(c,e,a)

def test_reversed_after_success_uses_current_state():
    c=Mock(); c.transfer.return_value=transfer('Reversed')
    result=review_transfer(c,{'mode':'Test','type':'transfer.succeeded','data':transfer()},T)
    assert result.status=='Reversed' and result.stale_event
    assert result.restored_minor==150000 and result.retained_fee_minor==2500

@pytest.mark.parametrize('change',[{'amount':150001},{'fee':True},{'fee':2501},
    {'recipient':{}},{'sourceWallet':'other'},{'status':'Failed'},{'organizationId':'other'}])
def test_transfer_rejects_conflict(change):
    c=Mock(); c.transfer.return_value=transfer() | change
    with pytest.raises(HePaidError):
        review_transfer(c,{'mode':'Test','type':'transfer.succeeded','data':transfer()},T)

def test_failed_transfer_restores_fee():
    c=Mock(); c.transfer.return_value=transfer('Failed')
    result=review_transfer(c,{'mode':'Test','type':'transfer.failed','data':transfer('Failed')},T)
    assert result.restored_minor==152500 and result.retained_fee_minor==0

def test_read_only_review_from_inbox(tmp_path):
    import json,hmac,hashlib
    from paysplit.store import Store
    from paysplit.hepaid_webhooks import HePaidInbox,HePaidSignature
    now=1796925600
    secret='whsec_fixture_only'
    s=Store(tmp_path/'evidence.db')
    box=HePaidInbox(s,HePaidSignature(secret,clock=lambda:now)); box.migrate()
    c,e=incoming()
    e.update(id='event-1',createdAt='2026-12-10T12:00:00+00:00')
    body=json.dumps(e).encode()
    sig=hmac.new(secret.encode(),str(now).encode()+b'.'+body,hashlib.sha256).hexdigest()
    box.receive(body,(('HePaid-Signature',f't={now},v1={sig}'),
                       ('HePaid-Event-Id','event-1'),('HePaid-Event-Type',e['type'])))
    assert review_inbox(s,c,'event-1',A).available_credit_minor==246250
    with s.connect() as db:
        assert db.execute('SELECT count(*) FROM journals').fetchone()[0]==0
        assert db.execute('SELECT state FROM hepaid_inbox').fetchone()[0]=='pending_review'
    with pytest.raises(HePaidError): review_inbox(s,c,'absent',A)
