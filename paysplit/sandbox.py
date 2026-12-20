"""Explicit bounded sandbox entry points. Never starts an external transfer."""
import argparse
import os
from .hepaid_sync import sync_mode,polling_settings
from pathlib import Path

REQUIRED=('DATABASE_URL','SMTP_HOST','SMTP_PORT','SMTP_USERNAME','SMTP_PASSWORD','SMTP_FROM',
 'SMTP_TLS_MODE','HEPAID_TEST_SECRET_KEY','HEPAID_WEBHOOK_SECRET','HEPAID_PRODUCT_ID',
 'HEPAID_ORGANIZATION_ID','DOJAH_SANDBOX_APP_ID','DOJAH_SANDBOX_SECRET_KEY','DOJAH_SANDBOX_WIDGET_ID')

def check_configuration():
    if os.environ.get('PAYSPLIT_AUTH_MODE')!='smtp' or os.environ.get('PAYSPLIT_WALLET_SANDBOX')!='1':
        raise ValueError('Explicit wallet sandbox mode required')
    if os.environ.get('PAYSPLIT_LOCAL_ONLY') or os.environ.get('PAYSPLIT_DEV_TOKENS'):
        raise ValueError('Fixture configuration prohibited')
    mode=sync_mode()
    if mode=='reconciliation': polling_settings()
    missing=[k for k in REQUIRED if (k!='HEPAID_WEBHOOK_SECRET' or mode=='webhook') and not os.environ.get(k,'').strip()]
    if missing: raise ValueError('Missing settings: '+', '.join(missing))
    from .hepaid_contract import validate_test_secret
    validate_test_secret(os.environ['HEPAID_TEST_SECRET_KEY'])
    if mode=='webhook' and not os.environ['HEPAID_WEBHOOK_SECRET'].startswith('whsec_'):
        raise ValueError('Webhook secret format invalid')
    if os.environ['SMTP_TLS_MODE'] not in ('ssl','starttls'):
        raise ValueError('TLS required')
    port=int(os.environ['SMTP_PORT'])
    if not 1<=port<=65535: raise ValueError('SMTP port invalid')

def main():
    p=argparse.ArgumentParser(description='PaySplit sandbox setup and bounded task execution')
    p.add_argument('action',choices=('check','migrate','serve','admin','tasks','kyc-check'))
    p.add_argument('--env-file',default=None)
    p.add_argument('--limit',type=int,default=20)
    p.add_argument('--send-notices',action='store_true',help='Explicitly allow SMTP delivery during task pass')
    a=p.parse_args()
    if not 1<=a.limit<=100: p.error('Limit must be 1–100')
    if a.env_file:
        from dotenv import load_dotenv
        if not Path(a.env_file).is_file(): p.error('Environment file unavailable')
        load_dotenv(a.env_file,override=False,interpolate=False)
    try:
        check_configuration()
    except ValueError as exc:
        # Only the missing variable names are safe to print. Other values are not.
        message=str(exc)
        p.exit(2,(message if message.startswith('Missing settings: ') else 'Sandbox configuration invalid')+'\n')
    if a.action=='check':
        print('Required environment settings present. No provider connectivity verified.')
        return
    try:
        from .postgres import PostgresStore
        if sync_mode()=='reconciliation':
            from .preflight import database_config
            store=database_config()
        else:
            store=PostgresStore(os.environ['DATABASE_URL'],os.environ.get('PAYSPLIT_DB_SCHEMA','paysplit'))
        if a.action=='migrate':
            store.migrate()
            from .api import app_from_env
            app_from_env()
            print('Sandbox schema initialized.')
            return
        if store.health()!=1: raise RuntimeError('Migration required')
        if a.action=='serve':
            import uvicorn
            uvicorn.run('paysplit.api:app_from_env',factory=True,host='127.0.0.1',port=8000)
            return
        if a.action=='admin':
            from .auth_cli import main as admin
            admin()
            return
        if a.action=='kyc-check':
            import json
            from .dojah import DojahSandbox
            from .kyc_diagnostics import inspect_verification
            email=input('PaySplit customer email: ').strip()
            print(json.dumps(inspect_verification(store,DojahSandbox.from_env(),email),indent=2))
            return
        from .api import app_from_env
        app_from_env() # check dedicated DB and initialize required schema
        if sync_mode()=='reconciliation':
            from .hepaid_polling import run_pass
            print(run_pass(store,limit=a.limit,send_notices=a.send_notices))
            return
        from .hepaid_ledger import WalletLedger
        from .hepaid_http import HePaidHTTP
        from .hepaid_worker import EventWorker
        from .hepaid_authorizations import Authorizations
        from .hepaid_outbound import Outbound
        ledger=WalletLedger(store)
        worker=EventWorker(ledger,HePaidHTTP.from_env())
        processed=0
        while processed<a.limit and worker.work_once(): processed+=1
        runs=Authorizations(ledger).schedule(a.limit)
        prepared=Outbound(ledger).prepare(a.limit)
        print('Inbox attempts:',processed,'Runs:',len(runs),'Outbound records:',prepared)
        if a.send_notices:
            from .mailer import SMTPMailer
            from .notification_delivery import NotificationDelivery
            notices=NotificationDelivery(store,SMTPMailer.from_env())
            notices.enqueue();notices.monthly()
            count=0
            while count<a.limit and notices.work_once(): count+=1
            print('Notice records processed:',count)
    except Exception:
        p.exit(1,'Sandbox operation failed; inspect private configuration and service health.\n')

if __name__=='__main__':
    main()
