import io
import json
from urllib.error import HTTPError, URLError
from unittest.mock import MagicMock
import pytest
from paysplit.hepaid_http import HePaidHTTP, HePaidError, NoRedirect, _decode
from paysplit.hepaid_contract import TEST_BASE

def client():
    c=HePaidHTTP('hp_test_sk_example')
    c._opener=MagicMock()
    response=c._opener.open.return_value.__enter__.return_value
    response.status=200
    response.read.return_value=b'{"success":true,"data":{"status":"Pending"},"error":null}'
    return c

def test_product_and_bearer():
    c=client()
    assert c.product()=={'status':'Pending'}
    req=c._opener.open.call_args.args[0]
    assert req.full_url==TEST_BASE+'/product'
    assert req.get_header('Authorization')=='Bearer hp_test_sk_example'
    assert req.get_method()=='GET'

def test_verify_fresh_key_per_call():
    c=client()
    c.verify('payment-1')
    c.verify('payment-1')
    reqs=[call.args[0] for call in c._opener.open.call_args_list]
    assert all(r.full_url==TEST_BASE+'/transactions/payment-1/verify' for r in reqs)
    assert all(r.get_method()=='POST' for r in reqs)
    assert reqs[0].get_header('Idempotency-key')!=reqs[1].get_header('Idempotency-key')

def test_get_transaction():
    c=client()
    c.transaction('payment-1')
    assert c._opener.open.call_args.args[0].full_url==TEST_BASE+'/transactions/payment-1'

def test_no_live_or_money_creating_route():
    c=client()
    for method,url in [('GET','https://api.hepaid.com/v1/product'),('POST',TEST_BASE+'/transactions'),('POST',TEST_BASE+'/transfers')]:
        with pytest.raises(ValueError): c._request(method,url,key='a')
    c._opener.open.assert_not_called()

def test_no_redirect():
    assert NoRedirect().redirect_request(None,None,302,'',{},'https://example.com') is None
    c=client()
    c._opener.open.side_effect=HTTPError(TEST_BASE,302,'redirect',{},io.BytesIO(b''))
    with pytest.raises(HePaidError,match='redirect_blocked'): c.product()

def test_safe_error_envelope():
    c=client()
    body=json.dumps({'success':False,'data':None,'error':{'code':'rate_limited','message':'private detail','details':None}}).encode()
    c._opener.open.side_effect=HTTPError(TEST_BASE,429,'rate limit',{},io.BytesIO(body))
    with pytest.raises(HePaidError,match='^rate_limited$') as exc: c.product()
    assert exc.value.status==429

def test_transport_unknown():
    c=client()
    c._opener.open.side_effect=URLError('sensitive transport details')
    with pytest.raises(HePaidError,match='^transport_outcome_unknown$'): c.verify('payment-1')
    assert c._opener.open.call_count==1

@pytest.mark.parametrize('raw,status',[
    (b'{}',200),(b'{"success":true,"success":true,"data":{},"error":null}',200),
    (b'{"success":true,"data":{},"error":null}',500),
    (b'{"success":false,"data":null,"error":{"code":"not_found"}}',200),
    (b'{"success":true,"data":NaN,"error":null}',200)])
def test_invalid_envelopes(raw,status):
    with pytest.raises(HePaidError,match='invalid_provider_response'): _decode(raw,status)


def reply(c,data):
    c._opener.open.return_value.__enter__.return_value.read.return_value=json.dumps(
        {'success':True,'data':data,'error':None}).encode()

def test_create_checkout_exact_payload_and_key():
    c=client()
    reply(c,{'reference':'order-1','mode':'Test','currency':'NGN','status':'Pending',
             'amount':500000,'checkoutUrl':'https://hepaid-checkout-dev-14573850302.europe-west1.run.app/pay/sample'})
    result=c.create_checkout(reference='order-1',amount_minor=500000,email='test@example.com',
                             name='Test User',idempotency_key='checkout-1')
    req=c._opener.open.call_args.args[0]
    assert req.full_url==TEST_BASE+'/transactions'
    assert req.get_header('Idempotency-key')=='checkout-1'
    assert json.loads(req.data)=={'reference':'order-1','amount':500000,'currency':'NGN',
        'customer':{'email':'test@example.com','name':'Test User'},'channels':['Card','BankTransfer']}
    assert result['status']=='Pending'

def funding(kind='virtual'):
    result={'reference':'salary-1','mode':'Test','currency':'NGN','status':'Active',
            'customer':{'externalId':'user-1'}}
    accounts=[{'accountNumber':'0000000001','bankName':'Sandbox Bank','bankCode':'000','accountName':'Test User'}]
    if kind=='wallet':
        result['fundingAccount']={'accounts':accounts}
    else:
        result['accounts']=accounts
    return result

def account_args():
    return dict(reference='salary-1',email='test@example.com',name='Test User',
                external_id='user-1',method='NIN',number='00000000000',idempotency_key='account-1')

@pytest.mark.parametrize('kind,route',[('virtual','virtual-accounts'),('wallet','wallets')])
def test_funding_create(kind,route):
    c=client(); reply(c,funding(kind))
    result=(c.create_virtual_account if kind=='virtual' else c.create_wallet)(**account_args())
    req=c._opener.open.call_args.args[0]
    assert req.full_url==TEST_BASE+'/'+route
    body=json.loads(req.data)
    assert body['identity']=={'type':'Nin','number':'00000000000'}
    assert body['customer']=={'externalId':'user-1','email':'test@example.com','name':'Test User'}
    assert req.get_header('Idempotency-key')=='account-1'
    assert result['status']=='Active'

@pytest.mark.parametrize('change',[{'mode':'Live'},{'currency':'USD'},{'reference':'other'},
    {'status':'Failed'},{'customer':{'externalId':'other'}},{'accounts':[]}])
def test_reject_invalid_account_evidence(change):
    c=client(); reply(c,{**funding(),**change})
    with pytest.raises(HePaidError): c.create_virtual_account(**account_args())

def test_invalid_identity_before_network():
    c=client()
    with pytest.raises(ValueError): c.create_virtual_account(**{**account_args(),'number':'123'})
    c._opener.open.assert_not_called()

def test_wallet_creation_no_bare_uuid():
    c=client()
    with pytest.raises(ValueError): c.create_wallet(**{**account_args(),'reference':'0192e0a1-0b6c-7a10-8000-0a1b2c3d4e0d'})
    c._opener.open.assert_not_called()

@pytest.mark.parametrize('method,args,path',[
    ('virtual_accounts',(1,25),'/virtual-accounts?page=1&pageSize=25'),
    ('wallets',(2,100),'/wallets?page=2&pageSize=100'),
    ('account_credits',('salary-1',3,50),'/virtual-accounts/salary-1/transactions?page=3&pageSize=50'),
    ('wallet_movements',('salary-1',1,25),'/wallets/salary-1/transactions?page=1&pageSize=25'),
    ('wallet_credit',('credit-1',),'/wallet-credits/credit-1'),
    ('wallet_credits',(1,25),'/wallet-credits?page=1&pageSize=25')])
def test_documented_read_routes(method,args,path):
    c=client()
    getattr(c,method)(*args)
    assert c._opener.open.call_args.args[0].full_url==TEST_BASE+path

def test_bad_pagination_and_path_are_blocked():
    c=client()
    for value in (True,0,101):
        with pytest.raises(ValueError): c.wallets(1,value)
    for ref in ('..','../secret','a?x=1','/x'):
        with pytest.raises(ValueError): c.account_credits(ref)
    c._opener.open.assert_not_called()


def resolved_recipient():
    return {'bankCode':'058','accountNumber':'0000000001','accountName':'Sandbox Recipient'}

def test_bank_directory_and_resolve():
    c=client()
    reply(c,[{'code':'058','name':'Sandbox Bank','logoUrl':'https://unused.example/logo'}])
    assert c.banks()==[{'code':'058','name':'Sandbox Bank'}]
    assert c._opener.open.call_args.args[0].full_url==TEST_BASE+'/banks?currency=NGN'
    reply(c,resolved_recipient())
    assert c.resolve_bank_account('058','0000000001')==resolved_recipient()
    assert c._opener.open.call_args.args[0].full_url==TEST_BASE+'/banks/resolve?currency=NGN&bankCode=058&accountNumber=0000000001'
    with pytest.raises(HePaidError): c.resolve_bank_account('058','0000000002')

def transfer_data():
    return {'reference':'payout-1','mode':'Test','status':'Pending','currency':'NGN',
            'amount':150000,'fee':2500,'recipient':resolved_recipient(),'sourceWallet':None}

def transfer_args():
    return dict(reference='payout-1',amount_minor=150000,resolved_recipient=resolved_recipient(),
                narration='Test settlement',idempotency_key='payout-key')

def test_transfer_request_preserves_fee_and_exact_recipient():
    c=client(); reply(c,transfer_data())
    result=c.create_transfer(**transfer_args())
    req=c._opener.open.call_args.args[0]
    assert req.full_url==TEST_BASE+'/transfers'
    assert req.get_header('Idempotency-key')=='payout-key'
    assert json.loads(req.data)=={'reference':'payout-1','amount':150000,'currency':'NGN',
        'recipient':resolved_recipient(),'narration':'Test settlement','sourceWallet':None}
    assert result['fee']==2500 and result['status']=='Pending'

@pytest.mark.parametrize('change',[{'amount':150001},{'currency':'USD'},{'fee':-1},
    {'fee':True},{'mode':'Live'},{'status':'Unknown'},{'recipient':{}},{'sourceWallet':'other'}])
def test_transfer_evidence_mismatch(change):
    c=client(); reply(c,{**transfer_data(),**change})
    with pytest.raises(HePaidError): c.create_transfer(**transfer_args())

def test_reversed_is_not_failed():
    c=client(); reply(c,{**transfer_data(),'status':'Reversed'})
    assert c.transfer('payout-1')['status']=='Reversed'
    assert c._opener.open.call_args.args[0].full_url==TEST_BASE+'/transfers/payout-1'
    reply(c,{'items':[],'page':1,'pageSize':25,'totalCount':0})
    assert c.transfers()['items']==[]
    assert c._opener.open.call_args.args[0].full_url==TEST_BASE+'/transfers?page=1&pageSize=25'

def test_balance_fields_and_mode():
    c=client(); row={'mode':'Test','currency':'NGN','available':1250000,'inTransit':150000}
    reply(c,[row]); assert c.balances()==[row]
    assert c._opener.open.call_args.args[0].full_url==TEST_BASE+'/balances'
    reply(c,[{**row,'mode':'Live'}])
    with pytest.raises(HePaidError): c.balances()

def test_transfer_invalid_amount_before_network():
    c=client()
    with pytest.raises(ValueError): c.create_transfer(**{**transfer_args(),'amount_minor':99})
    c._opener.open.assert_not_called()
