import pytest
from fastapi.testclient import TestClient
from unittest.mock import Mock
from paysplit.api import create_app
from paysplit.store import Store
from paysplit.auth import Auth
from paysplit.security import LIMIT

def test_credential_mutation_body_limit(tmp_path):
    s=Store(tmp_path/'bounded.db')
    app=create_app(s,auth=Auth(s,Mock()))
    with TestClient(app) as c:
        r=c.post('/v1/auth/login',content=b'x'*(LIMIT+1),headers={'Content-Type':'application/json'})
        assert r.status_code==413
        assert r.json()=={'error':{'code':'PAYLOAD_TOO_LARGE'}}
        assert r.headers['Cache-Control']=='no-store'
        r=c.post('/v1/auth/login',content=iter([b'x'*32768,b'y'*32768,b'z']),headers={'Content-Type':'application/json'})
        assert r.status_code==413
        assert c.post('/v1/auth/login',json={'email':'example@example.com','password':'fixture'}).status_code==401
