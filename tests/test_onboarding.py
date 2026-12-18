import os
from uuid import uuid4
from unittest.mock import Mock,MagicMock
import json
import pytest
from paysplit.store import Store
from paysplit.auth import Auth
from paysplit.onboarding import Onboarding
from paysplit.dojah import DojahSandbox,evaluate,KYCProviderError,MAX_BODY,MAX_RESULT_BODY
from paysplit.domain import DomainError
from paysplit.hepaid_ledger import WalletLedger
from paysplit.provisioning import Provisioning

class Mail:
    def send(self,*args): pass

@pytest.fixture(params=['sqlite','postgres'])
def env(request,tmp_path):
    schema=None
    if request.param=='sqlite': s=Store(tmp_path/'kyc.db')
    else:
        dsn=os.environ.get('PAY_SPLIT_TEST_DATABASE_URL')
        if not dsn: pytest.skip('PostgreSQL DSN missing')
        import psycopg
        from psycopg import sql
        from paysplit.postgres import PostgresStore
        schema='ps_kyc_'+uuid4().hex
        s=PostgresStore(dsn,schema); s.migrate()
    try:
        auth=Auth(s,Mail()); auth.migrate()
        auth.register('kyc@example.com','John','Musa','long fixture password','long fixture password','peer')
        with s.tx() as c:
            user=c.execute("SELECT id FROM auth_identities WHERE email='kyc@example.com'").fetchone()[0]
            c.execute('UPDATE auth_identities SET verified_at=1 WHERE id=?',(user,))
        client=Mock(); client.initiate.return_value=('DJ-test-reference','test-code')
        now=[1797000000]
        k=Onboarding(s,client,clock=lambda:now[0]); k.migrate()
        yield s,k,user,client,now
    finally:
        if schema:
            with psycopg.connect(dsn,autocommit=True) as c:
                c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

def record(method='BVN',**updates):
    return {'reference_id':'DJ-test-reference','status':True,'verification_status':'Completed',
        'id_type':method,'verification_type':method,'verification_mode':'LIVENESS',
        'data':{'government_data':{'status':True,'data':{method.lower():{'first_name':'John','last_name':'Musa',method.lower():'00000000000'}}},
                'selfie':{'status':True}}} | updates

@pytest.mark.parametrize('method',['BVN','NIN'])
def test_verified_flow(env,method):
    s,k,user,client,now=env
    assert k.status(user)['eligible'] is False
    assert k.profile(user,'NG','08012345678')['phone']=='+2348012345678'
    start=k.start(user,method)
    assert start['verification_url']=='https://identity.dojah.io/verify/test-code'
    assert k.start(user,method)==start
    client.initiate.assert_called_once()
    s.add_destination(user,'goal','wallet')
    with pytest.raises(DomainError): s.save_rule(user,'rule','goal','fixed',100,1,True)
    now[0]+=15
    client.result.return_value=record(method,verification_status='Pending')
    assert k.refresh(user)['status']=='pending_review'
    now[0]+=15
    client.result.return_value=record(method)
    assert k.refresh(user)['eligible']
    s.save_rule(user,'rule','goal','fixed',100,1,True)
    k.invalidate(user)
    assert not k.status(user)['eligible']
    with pytest.raises(DomainError): k.refresh(user)

def test_name_mismatch_and_invalid_profile(env):
    s,k,user,client,now=env
    for country,phone in [('US','08012345678'),('NG','12345')]:
        with pytest.raises(DomainError): k.profile(user,country,phone)
    k.profile(user,'NG','07012345678'); k.start(user,'BVN')
    now[0]+=15
    r=record(); r['data']['government_data']['data']['bvn']['first_name']='Other'
    client.result.return_value=r
    assert k.refresh(user)['status']=='action_required'
    assert not k.status(user)['eligible']

def test_missing_check_and_reference_rejected():
    r=record(); r['data']['selfie']['status']=False
    assert evaluate(r,'DJ-test-reference','BVN')=='action_required'
    with pytest.raises(KYCProviderError): evaluate(record(),'other','BVN')
    assert evaluate(record(verification_status='Failed'),'DJ-test-reference','BVN')=='rejected'
    assert evaluate(record(verification_status='Abandoned'),'DJ-test-reference','BVN')=='action_required'

def test_sandbox_transport():
    c=DojahSandbox('app','secret-test','widget'); c._opener=MagicMock()
    response=c._opener.open.return_value.__enter__.return_value
    response.read.return_value=json.dumps({'entity':{'reference_id':'DJ-test-reference','ucode':'test-code'}}).encode()
    assert c.initiate('customer','NIN','John','Musa')==('DJ-test-reference','test-code')
    req=c._opener.open.call_args.args[0]
    assert req.full_url=='https://sandbox.dojah.io/api/v1/kyc/verification/initiate'
    assert req.get_header('Authorization')=='secret-test'
    assert json.loads(req.data)['type']=='nin_with_selfie'
    response.read.return_value=json.dumps(record()).encode()
    assert c.result('DJ-test-reference')==record()
    assert c._opener.open.call_args.args[0].full_url.endswith('?reference_id=DJ-test-reference')

@pytest.mark.parametrize('wrap',[lambda r:r,lambda r:{'entity':r},lambda r:{'entity':{'data':r}},
                                lambda r:{'status':True,'reference_id':r['reference_id'],'entity':r}])
def test_result_accepts_intact_reference_bound_record(wrap):
    c=DojahSandbox('app','secret-test','widget'); c._opener=MagicMock()
    response=c._opener.open.return_value.__enter__.return_value
    r=record('NIN')
    response.read.return_value=json.dumps(wrap(r)).encode()
    assert c.result('DJ-test-reference')==r
    assert evaluate(c.result('DJ-test-reference'),'DJ-test-reference','NIN')=='approved'

@pytest.mark.parametrize('payload',[
    {'entity':record('NIN',reference_id='DJ-other-reference')},
    {'reference_id':'DJ-other-reference','entity':record('NIN')},
    {'status':False,'entity':record('NIN')},
    {'entity':{'status':True,'data':{'reference_id':'DJ-test-reference'}}},
    {'entity':{'verification_status':'Completed','data':{'reference_id':'DJ-test-reference'}}},
    {'entity':{'reference_id':'DJ-test-reference','verification_status':'Completed','data':record('NIN')}},
])
def test_result_rejects_conflicting_or_incomplete_envelopes(payload):
    c=DojahSandbox('app','secret-test','widget'); c._opener=MagicMock()
    c._opener.open.return_value.__enter__.return_value.read.return_value=json.dumps(payload).encode()
    with pytest.raises(KYCProviderError): c.result('DJ-test-reference')

def test_wrapped_response_does_not_override_failed_checks():
    c=DojahSandbox('app','secret-test','widget'); c._opener=MagicMock()
    r=record('NIN'); r['data']['selfie']['status']=False
    c._opener.open.return_value.__enter__.return_value.read.return_value=json.dumps({'status':True,'entity':r}).encode()
    assert evaluate(c.result('DJ-test-reference'),'DJ-test-reference','NIN')=='action_required'

def test_result_size_budget_is_bounded():
    c=DojahSandbox('app','secret-test','widget'); c._opener=MagicMock()
    response=c._opener.open.return_value.__enter__.return_value
    r=record('NIN',extra='x'*(MAX_BODY+1))
    response.read.return_value=json.dumps({'entity':r}).encode()
    assert c.result('DJ-test-reference')==r
    response.read.assert_called_with(MAX_RESULT_BODY+1)
    response.read.return_value=b'x'*(MAX_RESULT_BODY+1)
    with pytest.raises(KYCProviderError,match='RESPONSE_TOO_LARGE'): c.result('DJ-test-reference')

def test_wrapped_result_refresh_preserves_customer_eligibility_checks(env):
    s,k,user,client,now=env
    k.profile(user,'NG','08012345678'); k.start(user,'NIN')
    transport=DojahSandbox('app','secret-test','widget'); transport._opener=MagicMock()
    response=transport._opener.open.return_value.__enter__.return_value
    k.provider=transport
    now[0]+=15
    wrong=record('NIN'); wrong['data']['government_data']['data']['nin']['first_name']='Different'
    response.read.return_value=json.dumps({'entity':wrong}).encode()
    assert k.refresh(user)['status']=='action_required'
    assert not k.status(user)['eligible']
    now[0]+=15
    response.read.return_value=json.dumps({'entity':record('NIN')}).encode()
    assert k.refresh(user)['eligible']

def test_wallet_provisioning_requires_verified_unmasked_identifier(env):
    s,k,user,client,now=env
    ledger=WalletLedger(s); ledger.migrate()
    remote=Mock()
    p=Provisioning(k,ledger,remote,product_id='product',organization_id='org')
    with pytest.raises(DomainError): p.provision(user)
    k.profile(user,'NG','08012345678'); k.start(user,'BVN')
    now[0]+=15; client.result.return_value=record()
    assert k.refresh(user)['eligible']
    r=record(); r['data']['government_data']['data']['bvn']['bvn']='2*****12345'
    client.result.return_value=r
    with pytest.raises(DomainError,match='VERIFIED_IDENTIFIER_UNAVAILABLE'): p.provision(user)
    remote.create_wallet.assert_not_called()
    client.result.return_value=record()
    wallet={'reference':'ps-wallet-'+user,'id':'provider-wallet','mode':'Test','currency':'NGN',
            'productId':'product','organizationId':'org','status':'Active','customer':{'externalId':user},
            'fundingAccount':{'accounts':[{'accountNumber':'0000000001','accountName':'Test User','bankName':'Sandbox Bank','bankCode':'035'}]}}
    remote.create_wallet.return_value=wallet; remote.wallet.return_value=wallet
    assert p.provision(user)['accounts'][0]['accountNumber']=='0000000001'
    assert p.provision(user)['status']=='active'
    remote.create_wallet.assert_called_once()
    assert remote.create_wallet.call_args.kwargs['idempotency_key']=='ps-wallet-'+user
    with s.connect() as c:
        assert c.execute('SELECT count(*) FROM hp_wallet_binding').fetchone()[0]==1
