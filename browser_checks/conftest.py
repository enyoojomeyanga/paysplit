"""Chromium integration against a disposable SQLite application."""
import socket
import threading
import time
from unittest.mock import Mock
import pytest
import uvicorn
from paysplit.api import create_app
from paysplit.auth import Auth
from paysplit.store import Store
from paysplit.hepaid_webhooks import HePaidInbox,HePaidSignature
from paysplit.hepaid_ledger import WalletLedger
from paysplit.onboarding import Onboarding

class Mail:
    def __init__(self): self.codes={}
    def send(self,email,purpose,token=None):
        if token:self.codes[(email,purpose)]=token

@pytest.fixture
def workspace(tmp_path):
    store=Store(tmp_path/'browser.db')
    mail=Mail()
    auth=Auth(store,mail)
    ledger=WalletLedger(store)
    inbox=HePaidInbox(store,HePaidSignature('whsec_browser_test_fixture'))
    provider=Mock()
    provider.initiate.return_value=('DJ-browser-reference','browser-fixture-code')
    onboarding=Onboarding(store,provider)
    app=create_app(store,auth=auth,hepaid_inbox=inbox,wallet_ledger=ledger,onboarding=onboarding)
    sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    sock.bind(('127.0.0.1',0))
    sock.listen(128)
    base='http://127.0.0.1:'+str(sock.getsockname()[1])
    server=uvicorn.Server(uvicorn.Config(app,log_level='error',access_log=False))
    thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
    thread.start()
    try:
        deadline=time.monotonic()+10
        while not server.started and thread.is_alive() and time.monotonic()<deadline:
            time.sleep(.025)
        assert server.started
        yield base,store,auth,mail
    finally:
        server.should_exit=True
        thread.join(timeout=10)
        sock.close()
