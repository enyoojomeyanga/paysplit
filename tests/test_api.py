import pytest
from fastapi.testclient import TestClient
from concurrent.futures import ThreadPoolExecutor
from paysplit.store import Store
from paysplit.api import create_app

ALICE='a'*40; BOB='b'*40
@pytest.fixture
def env(tmp_path):
    s=Store(tmp_path/'api.db'); s.fixture_user('alice',True); s.fixture_user('bob',False)
    s.fixture_confirm_salary('alice','salary1','2026-12',10000)
    with TestClient(create_app(s,{ALICE:'alice',BOB:'bob'})) as client:
        yield s,client

def auth(token=ALICE): return {'Authorization':'Bearer '+token}
def make_rule(c,kind='wallet',value=3000,active=True,token=ALICE):
    r=c.post('/v1/destinations',json={'kind':kind},headers=auth(token)); assert r.status_code==201
    d=r.json()['id']; r=c.put(f'/v1/destinations/{d}/rule',json={'method':'fixed','value':value,'priority':1,'active':active},headers=auth(token)); assert r.status_code==200
    return d,r.json()['id']
def preview(c):
    r=c.get('/v1/salary-receipts/salary1/preview',headers=auth()); assert r.status_code==200
    return r.json()
def execute(c,p): return c.post('/v1/runs',json={'receipt_id':'salary1','revision':p['revision']},headers=auth())

def test_health_and_contract(env):
    _,c=env; assert c.get('/health').json()['status']=='ok'
    spec=c.get('/openapi.json').json(); assert '/v1/runs' in spec['paths']; assert spec['paths']['/v1/runs']['post']['security']
@pytest.mark.parametrize('headers',[{},auth('invalid'),{'Authorization':'Basic wrong'}])
def test_unauthorized(env,headers):
    _,c=env; r=c.get('/v1/me/balances',headers=headers); assert r.status_code==401 and r.json()['error']['code']=='UNAUTHENTICATED'
def test_wrong_user(env):
    _,c=env; d,_=make_rule(c)
    assert c.get('/v1/destinations',headers=auth(BOB)).json()==[]
    r=c.put(f'/v1/destinations/{d}/rule',json={'method':'fixed','value':1,'priority':1},headers=auth(BOB)); assert r.status_code==404
    assert c.get('/v1/salary-receipts',headers=auth(BOB)).json()==[]
def test_eligibility(env):
    _,c=env; d,_=make_rule(c,active=False,token=BOB)
    r=c.put(f'/v1/destinations/{d}/rule',json={'method':'fixed','value':1,'priority':1,'active':True},headers=auth(BOB)); assert r.status_code==403
@pytest.mark.parametrize('body',[{'method':'fixed','value':1.5,'priority':1},{'method':'fixed','value':True,'priority':1},{'method':'fixed','value':'100','priority':1},{'method':'percentage','value':10001,'priority':1},{'method':'fixed','value':100,'priority':0},{'method':'fixed','value':100,'priority':1,'user_id':'bob'}])
def test_invalid_rule(env,body):
    _,c=env; d,_=make_rule(c); r=c.put(f'/v1/destinations/{d}/rule',json=body,headers=auth()); assert r.status_code==422
    assert c.get('/v1/rules',headers=auth()).json()[0]['value']==3000

def test_run_preview_confirm_replay(env):
    s,c=env; d,_=make_rule(c); p=preview(c); assert p['remaining_minor']==7000
    r=execute(c,p); assert r.status_code==200; result=r.json(); assert result['status']=='successful'
    assert result['balances_minor']['salary:alice']==7000 and result['balances_minor']['wallet:'+d]==3000
    assert execute(c,p).json()['id']==result['id']; assert len(c.get('/v1/runs',headers=auth()).json())==1
    assert c.get('/v1/runs/'+result['id'],headers=auth(BOB)).status_code==404
    assert not s.verify()

def test_stale_preview(env):
    s,c=env; d,_=make_rule(c); p=preview(c)
    c.put(f'/v1/destinations/{d}/rule',json={'method':'fixed','value':4000,'priority':1,'active':True},headers=auth())
    r=execute(c,p); assert r.status_code==409 and r.json()['error']['code']=='PREVIEW_STALE'
    assert c.get('/v1/runs',headers=auth()).json()==[]; assert not s.verify()

def test_pending_no_fixture_endpoint(env):
    s,c=env; make_rule(c,kind='beneficiary'); result=execute(c,preview(c)).json()
    assert result['status']=='pending' and result['balances_minor']['reserved:alice']==3000
    assert 'idempotency_key' not in result['allocations'][0]
    for path in ['/v1/fixture/outcome','/v1/salary-receipts','/v1/kyc/approve']:
        assert c.post(path,json={},headers=auth()).status_code in (404,405)
    assert not s.verify()

def test_concurrent_confirmation(env):
    s,c=env; make_rule(c); p=preview(c)
    with ThreadPoolExecutor(max_workers=4) as pool:
        rs=list(pool.map(lambda _:execute(c,p),range(8)))
    assert all(r.status_code==200 for r in rs); assert len({r.json()['id'] for r in rs})==1; assert not s.verify()

def test_pagination(env):
    _,c=env; make_rule(c); make_rule(c)
    assert len(c.get('/v1/destinations?limit=1',headers=auth()).json())==1
    assert c.get('/v1/destinations?limit=101',headers=auth()).status_code==422

def test_local_factory_fails_closed(monkeypatch):
    from paysplit.api import app_from_env
    monkeypatch.delenv('PAYSPLIT_LOCAL_ONLY',raising=False)
    with pytest.raises(RuntimeError): app_from_env()
