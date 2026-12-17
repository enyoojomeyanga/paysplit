"""Independent bounded sandbox worker. No actual transfer dispatch."""
import argparse
import json
import os
import time
from pathlib import Path
from .hepaid_sync import sync_mode,polling_settings
from .hepaid_reconciliation import Reconciliation
from .hepaid_http import HePaidHTTP
from .hepaid_ledger import WalletLedger
from .hepaid_authorizations import Authorizations
from .hepaid_outbound import Outbound
from .preflight import database_config,database_probe

def check_worker():
    if (os.environ.get('PAYSPLIT_AUTH_MODE')!='smtp'
            or os.environ.get('PAYSPLIT_WALLET_SANDBOX')!='1'
            or os.environ.get('PAYSPLIT_LOCAL_ONLY') or os.environ.get('PAYSPLIT_DEV_TOKENS')
            or sync_mode()!='reconciliation'):
        raise ValueError('Explicit reconciliation sandbox required')
    settings=polling_settings()
    client=HePaidHTTP(os.environ['HEPAID_TEST_SECRET_KEY'],timeout=settings['timeout'])
    store=database_config()
    if database_probe(store)!='CONNECTED_SCHEMA_PRESENT':
        raise ValueError('Migration required')
    return store,client,settings

def run_pass(store,*,limit=20,send_notices=False,client=None,settings=None):
    settings=settings or polling_settings()
    ledger=WalletLedger(store,reconciliation=True)
    worker=Reconciliation(ledger,client or HePaidHTTP(os.environ['HEPAID_TEST_SECRET_KEY'],timeout=settings['timeout']),
        product_id=os.environ['HEPAID_PRODUCT_ID'],organization_id=os.environ['HEPAID_ORGANIZATION_ID'],
        page_size=settings['page_size'],request_limit=settings['request_limit'])
    result=worker.run(limit)
    if result['status'] in ('complete','incomplete'):
        result['runs']=len(Authorizations(ledger).schedule(limit))
        result['outbound_prepared']=Outbound(ledger).prepare(limit)
    # Notification delivery is explicitly enabled, not implicit provider work.
    if send_notices and result['status'] in ('complete','incomplete'):
        from .mailer import SMTPMailer
        from .notification_delivery import NotificationDelivery
        notices=NotificationDelivery(store,SMTPMailer.from_env())
        notices.enqueue();notices.monthly()
        count=0
        while count<limit and notices.work_once(): count+=1
        result['notices_processed']=count
    return result

def main():
    p=argparse.ArgumentParser(description='PaySplit sandbox reconciliation; no external transfer dispatch')
    actions=p.add_mutually_exclusive_group(required=True)
    actions.add_argument('--once',action='store_true')
    actions.add_argument('--loop',action='store_true')
    p.add_argument('--env-file')
    p.add_argument('--limit',type=int,default=20)
    p.add_argument('--send-notices',action='store_true')
    a=p.parse_args()
    if not 1<=a.limit<=100: p.error('Limit must be 1–100')
    try:
        if a.env_file:
            if not Path(a.env_file).is_file(): raise ValueError()
            from dotenv import load_dotenv
            import logging
            logging.getLogger('dotenv.main').disabled=True
            load_dotenv(a.env_file,override=False,interpolate=False)
        store,client,settings=check_worker()
        while True:
            try:
                result=run_pass(store,limit=a.limit,send_notices=a.send_notices,client=client,settings=settings)
                print(json.dumps(result),flush=True)
                if not a.loop:
                    return 0 if result['status'] in ('complete','incomplete','busy') else 1
            except Exception:
                print('Reconciliation pass failed; inspect private service health.',flush=True)
                if not a.loop: return 1
            time.sleep(settings['interval'])
    except KeyboardInterrupt:
        return 0
    except Exception:
        p.exit(1,'Reconciliation unavailable; confirm private configuration and migrations.\n')

if __name__=='__main__':
    raise SystemExit(main())
