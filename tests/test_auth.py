import os
from uuid import uuid4
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient
from paysplit.store import Store
from paysplit.auth import Auth, digest
from paysplit.api import create_app
from paysplit.mailer import SMTPMailer

PASSWORD='a long correct password'
EMAIL='alice@example.com'

class Mailbox:
    def __init__(self): self.messages=[]
    def send(self,email,purpose,token=None): self.messages.append((email,purpose,token))
    def latest(self,purpose): return next(x[2] for x in reversed(self.messages) if x[1]==purpose)

@pytest.fixture(params=['sqlite','postgres'])
def app(request,tmp_path):
    schema=None
    if request.param=='sqlite':
        store=Store(tmp_path/'auth.db')
    else:
        dsn=os.environ.get('PAY_SPLIT_TEST_DATABASE_URL')
        if not dsn: pytest.skip('PostgreSQL test DSN missing')
        import psycopg
        from psycopg import sql
        from paysplit.postgres import PostgresStore
        schema='ps_auth_'+uuid4().hex
        store=PostgresStore(dsn,schema)
        store.migrate()
    mail=Mailbox()
    now=[1700000000]
    auth=Auth(store,mail,clock=lambda:now[0])
    try:
        with TestClient(create_app(store,auth=auth)) as client:
            yield client,auth,mail,now
    finally:
        if schema:
            with psycopg.connect(dsn,autocommit=True) as c:
                c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

def post(c,path,body):
    return c.post('/v1/auth/'+path,json=body)

def signup(c,email=EMAIL,**extra):
    return post(c,'register',dict(email=email,first_name='Alice',last_name='Test',password=PASSWORD,confirm_password=PASSWORD,**extra))

def login(c,email=EMAIL,password=PASSWORD):
    return post(c,'login',dict(email=email,password=password))

def headers(token):
    return {'Authorization':'Bearer '+token}

def ready(c,mail):
    assert signup(c).status_code==202
    assert post(c,'verify-email',{'token':mail.latest('verify')}).status_code==200
    r=login(c)
    assert r.status_code==200
    return r.json()['access_token']

def test_registration_email_gate(app):
    c,a,m,now=app
    assert signup(c).status_code==202
    assert login(c).status_code==403
    assert c.get('/v1/me/balances').status_code==401
    token=m.latest('verify')
    with a.store.connect() as db:
        row=db.execute('SELECT * FROM auth_identities').fetchone()
        assert row['password_hash'].startswith('$argon2id$')
        assert PASSWORD not in row['password_hash']
        assert db.execute('SELECT eligible FROM users').fetchone()[0]==0
        assert db.execute('SELECT digest FROM auth_challenges').fetchone()[0]==digest(token)
    assert post(c,'verify-email',{'token':token}).status_code==200
    assert post(c,'verify-email',{'token':token}).status_code==400
    session=login(c).json()['access_token']
    assert c.get('/v1/me/balances',headers=headers(session)).json()['eligible'] is False
    assert c.get('/v1/auth/me',headers=headers(session)).json()['email']==EMAIL
    assert c.get('/v1/admin/overview',headers=headers(session)).status_code==403
    dest=c.post('/v1/destinations',json={'kind':'wallet'},headers=headers(session)).json()['id']
    assert c.put('/v1/destinations/'+dest+'/rule',json={'method':'fixed','value':100,'priority':1,'active':True},headers=headers(session)).status_code==403

def test_reset_invalidates_sessions(app):
    c,a,m,now=app
    session=ready(c,m)
    assert post(c,'forgot-password',{'email':EMAIL}).status_code==202
    code=m.latest('reset')
    new='another long password'
    body={'token':code,'password':new,'confirm_password':new}
    assert post(c,'reset-password',body).status_code==200
    assert post(c,'reset-password',body).status_code==400
    assert c.get('/v1/auth/me',headers=headers(session)).status_code==401
    assert login(c).status_code==401
    assert login(c,password=new).status_code==200

def test_expiration_resend_and_logout(app):
    c,a,m,now=app
    assert signup(c).status_code==202
    old=m.latest('verify')
    now[0]+=1801
    assert post(c,'verify-email',{'token':old}).status_code==400
    assert post(c,'resend-verification',{'email':EMAIL}).status_code==202
    code=m.latest('verify')
    assert post(c,'verify-email',{'token':code}).status_code==200
    session=login(c).json()['access_token']
    assert c.post('/v1/auth/logout',headers=headers(session)).status_code==200
    assert c.get('/v1/auth/me',headers=headers(session)).status_code==401
    session=login(c).json()['access_token']
    now[0]+=28801
    assert c.get('/v1/auth/me',headers=headers(session)).status_code==401

def test_generic_responses_and_rate_limit(app):
    c,a,m,now=app
    assert signup(c).json()==signup(c).json()=={'status':'accepted'}
    assert signup(c,role='admin').status_code==422
    assert post(c,'forgot-password',{'email':'unknown@example.com'}).json()=={'status':'accepted'}
    for _ in range(5):
        assert login(c,password='wrong').status_code==401
    assert login(c,password='wrong').status_code==429

def test_admin_boundary(app):
    c,a,m,now=app
    identity=a.provision_admin('operator@example.com','Admin','Test',PASSWORD)
    assert post(c,'verify-email',{'token':m.latest('verify')}).status_code==200
    token=login(c,'operator@example.com').json()['access_token']
    assert c.get('/v1/admin/overview',headers=headers(token)).status_code==200
    assert c.get('/v1/me/balances',headers=headers(token)).status_code==403
    with a.store.tx() as db:
        db.execute('UPDATE administrators SET active=0 WHERE id=?',(identity,))
    assert c.get('/v1/admin/overview',headers=headers(token)).status_code==403
    with pytest.raises(ValueError):
        create_app(a.store,{'x'*40:'fixture'},auth=a)

def test_smtp_requires_tls():
    with pytest.raises(ValueError):
        SMTPMailer('smtp.example.com',25,'user','secret',EMAIL,'plain')
    with patch('paysplit.mailer.smtplib.SMTP') as smtp:
        client=smtp.return_value.__enter__.return_value
        mailer=SMTPMailer('smtp.example.com',587,'user','secret',EMAIL,'starttls')
        mailer.send(EMAIL,'verify','test-token')
        methods=[x[0] for x in client.method_calls]
        assert methods.index('starttls')<methods.index('login')<methods.index('send_message')
