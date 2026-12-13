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
