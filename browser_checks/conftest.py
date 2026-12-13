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


@pytest.fixture
def funded_workspace(workspace):
    """Seed solely through synthetic signed inbox and independent mock provider read."""
    import hashlib,hmac,json
    from datetime import datetime,timezone,timedelta
    base,store,auth,mail=workspace
    email='funded@example.com'
    password='disposable funded test password'
    auth.register(email,'Funded','Tester',password,password,'fixture')
    auth.verify(mail.codes[(email,'verify')],'fixture')
    with store.connect() as c:
        user=c.execute('SELECT id FROM auth_identities WHERE email=?',(email,)).fetchone()[0]
    store.fixture_eligibility(user,True)
    ledger=WalletLedger(store)
    ledger.bind(user,reference='browser-wallet',provider_id='browser-wallet-id',product_id='product-browser',organization_id='org-browser')
    store.add_destination(user,'browser-goal','wallet')
    store.save_rule(user,'browser-rule','browser-goal','fixed',50000,1,True)
    scope={'mode':'Test','currency':'NGN','productId':'product-browser','organizationId':'org-browser'}
    wallet={**scope,'reference':'browser-wallet','id':'browser-wallet-id','status':'Active','customer':{'externalId':user},'link':None}
    paid=(datetime.now(timezone.utc)-timedelta(seconds=10)).isoformat()
    transaction={**scope,'reference':'browser-credit','id':'browser-credit-id','status':'Succeeded',
        'paymentMethod':'BankTransfer','source':'Wallet','walletId':'browser-wallet-id',
        'amountPaid':250000,'fee':3750,'feePaidBy':'Recipient','amountRefunded':0,'paidAt':paid}
    event={'id':'browser-credit-event','type':'wallet.credited','mode':'Test','createdAt':paid,
           'data':{'wallet':wallet,'transaction':transaction}}
    body=json.dumps(event).encode()
    secret='whsec_browser_test_fixture'
    now=int(time.time())
    signature=hmac.new(secret.encode(),str(now).encode()+b'.'+body,hashlib.sha256).hexdigest()
    inbox=HePaidInbox(store,HePaidSignature(secret))
    inbox.receive(body,(('HePaid-Signature',f't={now},v1={signature}'),('HePaid-Event-Id',event['id']),('HePaid-Event-Type',event['type'])))
    client=Mock();client.wallet.return_value=wallet;client.verify.return_value=transaction
    from paysplit.hepaid_worker import EventWorker
    worker=EventWorker(ledger,client);worker.migrate()
    assert worker.work_once()
    return base,email,password,ledger,user
