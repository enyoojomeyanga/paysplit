import os
from uuid import uuid4
from unittest.mock import Mock,MagicMock
import json
import pytest
from paysplit.store import Store
from paysplit.auth import Auth
from paysplit.onboarding import Onboarding
from paysplit.dojah import DojahSandbox,evaluate,government_identity,KYCProviderError,MAX_BODY,MAX_RESULT_BODY
from paysplit.domain import DomainError
from paysplit.hepaid_ledger import WalletLedger
from paysplit.provisioning import Provisioning
from paysplit.kyc_diagnostics import inspect_verification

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

def wrapped_identity(method='BVN',**updates):
    r=record(method,**updates)
    lookup=r['data']['government_data']['data']
    lookup[method.lower()]={'entity':lookup[method.lower()]}
    return r

@pytest.mark.parametrize('method',['BVN','NIN'])
def test_government_lookup_entity_is_read_without_merging(method):
    r=wrapped_identity(method)
    assert government_identity(r,method)==record(method)['data']['government_data']['data'][method.lower()]
    assert evaluate(r,'DJ-test-reference',method)=='approved'
    r['data']['government_data']['data'][method.lower()]['status']=True
    assert evaluate(r,'DJ-test-reference',method)=='approved'

@pytest.mark.parametrize('lookup',[
    {'entity':None},
    {'entity':{}},
    {'entity':{'first_name':'John'}},
    {'entity':{'first_name':'John','last_name':'  '}},
    {'entity':{'first_name':'John','last_name':'Musa'},'status':False},
    {'entity':{'first_name':'John','last_name':'Musa','status':False}},
    {'entity':{'first_name':'John','last_name':'Musa'},'nin':'00000000000'},
    {'entity':{'first_name':'John','last_name':'Musa'},'first_name':'Other'},
    {'entity':{'entity':{'first_name':'John','last_name':'Musa'}}},
    {'entity':{'first_name':'John','last_name':'Musa'},'error':'failed'},
    {'first_name':'John','last_name':'Musa','status':False},
])
def test_government_lookup_rejects_failed_mixed_or_malformed_evidence(lookup):
    r=record('NIN')
    r['data']['government_data']['data']['nin']=lookup
    assert government_identity(r,'NIN') is None
    assert evaluate(r,'DJ-test-reference','NIN')=='action_required'

@pytest.mark.parametrize('method',['BVN','NIN'])
def test_nested_government_lookup_refresh_keeps_name_checks(env,method):
    s,k,user,client,now=env
    k.profile(user,'NG','08012345678'); k.start(user,method)
    now[0]+=15
    r=wrapped_identity(method)
    person=r['data']['government_data']['data'][method.lower()]['entity']
    person['first_name']='Different'
    client.result.return_value=r
    assert k.refresh(user)['status']=='action_required'
    assert not k.status(user)['eligible']
    person['first_name']='John'
    now[0]+=15
    assert k.refresh(user)['eligible']

def test_kyc_diagnostic_read_only_and_private(env):
    s,k,user,client,now=env
    assert inspect_verification(s,client,'kyc@example.com')=={'status':'NO_VERIFICATION_FOUND'}
    k.profile(user,'NG','08012345678'); k.start(user,'NIN')
    r=wrapped_identity('NIN')
    person=government_identity(r,'NIN')
    del person['nin']
    client.result.return_value=r
    check=inspect_verification(s,client,'KYC@example.com')
    assert check=={'saved_status':'in_progress','provider_evaluation':'approved',
                   'identity_record_available':True,'name_match':True,
                   'matches_documented_sample_name':True,'matches_test_identifier':False,
                   'verified_identifier':'unavailable'}
    assert k.status(user)['status']=='in_progress'
    assert not k.status(user)['eligible']
    person['nin']='00000000000'
    check=inspect_verification(s,client,'kyc@example.com')
    assert check['verified_identifier']=='full_11_digits'
    assert check['matches_test_identifier'] is False
    assert '00000000000' not in json.dumps(check)
    assert 'John' not in json.dumps(check)
    person['nin']='0*****00000'
    check=inspect_verification(s,client,'kyc@example.com')
    assert check['verified_identifier']=='masked_or_invalid'
    assert check['matches_test_identifier'] is False
    assert person['nin'] not in json.dumps(check)
    person['nin']='70123456789'
    check=inspect_verification(s,client,'kyc@example.com')
    assert check['matches_test_identifier'] is True
    assert check['verified_identifier']=='full_11_digits'
    assert person['nin'] not in json.dumps(check)
    assert k.status(user)['status']=='in_progress'
    assert not k.status(user)['eligible']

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

@pytest.mark.parametrize('make_record',[record,wrapped_identity])
def test_wallet_provisioning_requires_verified_unmasked_identifier(env,make_record):
    s,k,user,client,now=env
    ledger=WalletLedger(s); ledger.migrate()
    remote=Mock()
    p=Provisioning(k,ledger,remote,product_id='product',organization_id='org')
    with pytest.raises(DomainError): p.provision(user)
    k.profile(user,'NG','08012345678'); k.start(user,'BVN')
    now[0]+=15; client.result.return_value=make_record()
    assert k.refresh(user)['eligible']
    r=make_record(); person=government_identity(r,'BVN'); del person['bvn']
    client.result.return_value=r
    with pytest.raises(DomainError,match='VERIFIED_IDENTIFIER_UNAVAILABLE'): p.provision(user)
    remote.create_wallet.assert_not_called()
    person['bvn']='2*****12345'
    client.result.return_value=r
    with pytest.raises(DomainError,match='VERIFIED_IDENTIFIER_UNAVAILABLE'): p.provision(user)
    remote.create_wallet.assert_not_called()
    client.result.return_value=make_record()
    wallet={'reference':'ps-wallet-'+user,'id':'provider-wallet','mode':'Test','currency':'NGN',
            'productId':'product','organizationId':'org','status':'Active','customer':{'externalId':user},
            'fundingAccount':{'accounts':[{'accountNumber':'0000000001','accountName':'Test User','bankName':'Sandbox Bank','bankCode':'035'}]}}
    remote.create_wallet.return_value=wallet; remote.wallet.return_value=wallet
    assert p.provision(user)['accounts'][0]['accountNumber']=='0000000001'
    assert p.provision(user)['status']=='active'
    remote.create_wallet.assert_called_once()
    assert remote.create_wallet.call_args.kwargs['number']=='00000000000'
    assert remote.create_wallet.call_args.kwargs['idempotency_key']=='ps-wallet-'+user
    with s.connect() as c:
        assert c.execute('SELECT count(*) FROM hp_wallet_binding').fetchone()[0]==1
