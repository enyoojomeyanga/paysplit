"""Disposable, synthetic HTTP integration demo. Never contact a real provider."""
import json
import secrets
from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import datetime, timezone
from time import time
from fastapi.testclient import TestClient
from .store import Store
from .api import create_app
from .automation import Automation
from .webhooks import LocalWebhook, sign
from .reconciliation import Statement, StatementRecord, reconcile


def main():
    with TemporaryDirectory() as path:
        s=Store(Path(path)/'demo.db'); s.fixture_user('demo',True)
        s.add_destination('demo','savings','wallet'); s.save_rule('demo','savings-rule','savings','fixed',20_000_000,1,True)
        s.add_destination('demo','family','beneficiary'); s.save_rule('demo','family-rule','family','fixed',10_000_000,2,True)
        secret=secrets.token_bytes(32); h=LocalWebhook(s,secret)
        h.bind_collection('demo','test-collection'); h.bind_recipient('demo','family','test-recipient')
        with TestClient(create_app(s,{secrets.token_hex(32):'demo'},webhook=h)) as client:
            def send(event):
                body=json.dumps(event).encode(); timestamp=str(int(time()))
                response=client.post('/v1/local/webhooks',content=body,headers={'x-local-timestamp':timestamp,'x-local-signature':sign(secret,timestamp,body)})
                response.raise_for_status(); return response.json()
            salary={'event_id':'salary-event','event_type':'salary.confirmed','data':{'reference':'salary-reference','collection_reference':'test-collection','amount_minor':60_000_000,'currency':'NGN','status':'confirmed','confirmed_at':datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}}
            first=send(salary); duplicate=send(salary)
            a=Automation(s); run=a.schedule()[0]; job=a.claim()
            # The demo supplies a synthetic provider outcome, not a real dispatched transfer.
            result=send({'event_id':'payout-event','event_type':'payout.updated','data':{'idempotency_key':job.key,'recipient_reference':'test-recipient','reference':'transfer-reference','amount_minor':10_000_000,'currency':'NGN','status':'settled'}})
            report=s.report('demo',run)
            statement=Statement((StatementRecord('salary','salary-reference','test-collection',60_000_000,'NGN','confirmed'),StatementRecord('payout','transfer-reference','test-recipient',10_000_000,'NGN','settled',job.key)),True)
            reconciliation=reconcile(s,statement)
            assert first['effect']=='receipt_posted' and duplicate['status']=='duplicate'
            assert report['balances']=={'salary:demo':30_000_000,'reserved:demo':0,'wallet:savings':20_000_000}
            assert reconciliation['status']=='matched' and not a.verify()
            print(json.dumps({'environment':'synthetic local contract; no real funds','first_webhook':first,'duplicate_webhook':duplicate,'payout_webhook':result,'run_status':report['status'],'balances_minor':report['balances'],'reconciliation':reconciliation,'internal_issues':a.verify()},indent=2))

if __name__=='__main__': main()
