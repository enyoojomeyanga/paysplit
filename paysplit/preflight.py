"""Private, independently selectable sandbox readiness checks.

No secret values, provider payloads, exception messages or user identifiers are
printed. Default mode makes no network requests. Explicit probes are read-only
or SMTP authentication only; the opt-in direct KYC probe sends only
provider-authorized test data. No mail, wallet or transfer created.
"""
import argparse
import json
import os
import smtplib
import ssl
from pathlib import Path

from .auth import allowed_emails_from_env
from .hepaid_sync import sync_mode,polling_settings
from .dojah import DojahSandbox, KYCProviderError
from .dojah_prefill import SAMPLE_NAMES
from .direct_kyc import DirectSandbox, TEST_IDS
from .domain import DomainError
from .hepaid_http import HePaidHTTP, HePaidError
from .hepaid_webhooks import HePaidSignature
from .mailer import SMTPMailer
from .postgres import PostgresStore

GROUPS={
    'database':('DATABASE_URL',),
    'smtp':('SMTP_HOST','SMTP_PORT','SMTP_USERNAME','SMTP_PASSWORD','SMTP_FROM','SMTP_TLS_MODE'),
    'hepaid':('HEPAID_TEST_SECRET_KEY','HEPAID_PRODUCT_ID','HEPAID_ORGANIZATION_ID'),
    'webhook':('HEPAID_WEBHOOK_SECRET',),
    'dojah':('DOJAH_SANDBOX_APP_ID','DOJAH_SANDBOX_SECRET_KEY','DOJAH_SANDBOX_WIDGET_ID'),
}

def database_config():
    from psycopg.conninfo import conninfo_to_dict
    dsn=os.environ['DATABASE_URL']
    parts=conninfo_to_dict(dsn)
    if not parts.get('host') or not parts.get('dbname') or ',' in parts['host']:
        raise ValueError('Direct database connection required')
    if parts.get('sslmode')!='verify-full':
        raise ValueError('Certificate-verified TLS required')
    return PostgresStore(dsn,os.environ.get('PAYSPLIT_DB_SCHEMA','paysplit'))

def database_probe(store):
    with store.connect() as c:
        c.execute('BEGIN')
        c.execute('SET TRANSACTION READ ONLY')
        if c.execute('SELECT 1').fetchone()[0]!=1:
            raise RuntimeError()
        tables=('schema_version','auth_identities','hp_wallet_binding','hepaid_inbox','hp_event_work','hp_mail_queue','hp_rule_names')
        if sync_mode()=='reconciliation':
            from .hepaid_reconciliation import TABLES
            tables+=TABLES
        for table in tables:
            if c.execute('SELECT to_regclass(?)',(table,)).fetchone()[0] is None:
                return 'CONNECTED_SCHEMA_INCOMPLETE'
        if c.execute('SELECT version FROM schema_version').fetchone()[0]!=1:
            return 'CONNECTED_SCHEMA_VERSION_UNSUPPORTED'
    return 'CONNECTED_SCHEMA_PRESENT'

def smtp_probe(mailer):
    context=ssl.create_default_context()
    if mailer.mode=='ssl':
        with smtplib.SMTP_SSL(mailer.host,mailer.port,timeout=10,context=context) as server:
            server.login(mailer.username,mailer.password)
    else:
        with smtplib.SMTP(mailer.host,mailer.port,timeout=10) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(mailer.username,mailer.password)
    return 'AUTHENTICATED_NO_MAIL_SENT'

def hepaid_config():
    for k in ('HEPAID_PRODUCT_ID','HEPAID_ORGANIZATION_ID'):
        PostgresStore._identifier(os.environ[k])
    return HePaidHTTP.from_env()

def hepaid_probe(client):
    # The supplied API reference documents GET /product. Its exact response
    # schema was not supplied. Do not infer ownership or expose the response.
    data=client.product()
    if sync_mode()=='reconciliation':
        if not isinstance(data,dict) or (data.get('mode'),data.get('productId'),data.get('organizationId'))!=('Test',os.environ['HEPAID_PRODUCT_ID'],os.environ['HEPAID_ORGANIZATION_ID']):
            raise HePaidError('configured_scope_mismatch')
        return 'TEST_PRODUCT_SCOPE_VERIFIED'
    return 'READ_ACCEPTED_SCOPE_NOT_VERIFIED'

def report(*,database=False,smtp=False,hepaid=False,dojah_direct=None):
    mode=(os.environ.get('PAYSPLIT_AUTH_MODE')=='smtp'
        and os.environ.get('PAYSPLIT_WALLET_SANDBOX')=='1'
        and not os.environ.get('PAYSPLIT_LOCAL_ONLY')
        and not os.environ.get('PAYSPLIT_DEV_TOKENS'))
    result={'mode':'SANDBOX' if mode else 'BLOCKED'}
    try:
        sync=sync_mode()
        if sync=='reconciliation': polling_settings()
    except ValueError:
        sync=None;mode=False;result['mode']='BLOCKED'
    result['sync_mode']=sync
    checks={
        'database':(database_config,database_probe if database else None),
        'smtp':(SMTPMailer.from_env,smtp_probe if smtp else None),
        'hepaid':(hepaid_config,hepaid_probe if hepaid else None),
        'webhook':(lambda:HePaidSignature(os.environ['HEPAID_WEBHOOK_SECRET']),None),
        'dojah':(DojahSandbox.from_env,None),
    }
    for name,(configure,probe) in checks.items():
        if name=='webhook' and sync=='reconciliation' and mode:
            result[name]={'status':'NOT_REQUIRED_API_RECONCILIATION'}
            continue
        missing=[k for k in GROUPS[name] if not os.environ.get(k,'').strip()]
        if missing:
            result[name]={'status':'MISSING','variables':missing}
            continue
        if not mode:
            result[name]={'status':'BLOCKED_MODE'}
            continue
        try:
            client=configure()
        except Exception:
            result[name]={'status':'INVALID_CONFIGURATION'}
            continue
        if probe is None:
            result[name]={'status':'FORMAT_OK_NOT_CONNECTED'}
            continue
        try:
            result[name]={'status':probe(client)}
        except HePaidError as exc:
            status='AUTH_REJECTED' if exc.status in (401,403) else 'PROBE_FAILED'
            result[name]={'status':status}
        except smtplib.SMTPAuthenticationError:
            result[name]={'status':'AUTH_REJECTED'}
        except Exception:
            result[name]={'status':'PROBE_FAILED'}
    enabled=os.environ.get('DOJAH_SANDBOX_DIRECT_ENABLED','0')
    if dojah_direct or enabled!='0':
        if not mode:
            result['dojah_direct']={'status':'BLOCKED_MODE'}
        else:
            try:
                direct=DirectSandbox.from_env(DojahSandbox.from_env(),probe=bool(dojah_direct))
                if dojah_direct:
                    if direct.verify(dojah_direct,TEST_IDS[dojah_direct],*SAMPLE_NAMES[dojah_direct]) is not True:
                        raise DomainError('DIRECT_KYC_NOT_APPROVED')
                    result['dojah_direct']={'status':'SANDBOX_BIOMETRIC_CHECKS_PASSED','method':dojah_direct}
                else:
                    result['dojah_direct']={'status':'FORMAT_OK_NOT_CONNECTED','methods':list(direct.methods)}
            except DomainError as exc:
                # Fixed codes from the strict direct adapter only.
                code=str(exc)
                allowed={'DIRECT_KYC_NOT_CONFIGURED','SANDBOX_TEST_IDENTIFIER_REQUIRED',
                         'DIRECT_KYC_FACE_MATCH_FAILED','DIRECT_KYC_NAME_MISMATCH',
                         'DIRECT_KYC_IDENTIFIER_MISMATCH','DIRECT_KYC_LIVENESS_FAILED','DIRECT_KYC_NOT_APPROVED'}
                result['dojah_direct']={'status':'PROBE_FAILED','reason':code if code in allowed else 'CHECK_FAILED'}
            except KYCProviderError:
                result['dojah_direct']={'status':'PROBE_FAILED','reason':'VERIFICATION_PROVIDER_UNAVAILABLE'}
            except Exception:
                result['dojah_direct']={'status':'INVALID_CONFIGURATION'}
    try:
        invited=allowed_emails_from_env()
        result['invitations']={'status':'CONFIGURED' if invited else 'LOCAL_UNRESTRICTED'}
    except Exception:
        result['invitations']={'status':'INVALID_CONFIGURATION'}
    return result

def main():
    parser=argparse.ArgumentParser(description='Private PaySplit preflight (sanitized output only)')
    parser.add_argument('--env-file',required=True)
    parser.add_argument('--database',action='store_true',help='Read-only database connectivity and schema check')
    parser.add_argument('--smtp-auth',action='store_true',help='Authenticate to SMTP over TLS; send nothing')
    parser.add_argument('--hepaid-read',action='store_true',help='GET /product only; use after confirming free test access')
    parser.add_argument('--dojah-direct',choices=tuple(TEST_IDS),help='Explicit provider sandbox biometric probe; authorized test image required; no wallet or account changed')
    args=parser.parse_args()
    if not Path(args.env_file).is_file():
        parser.error('Environment file unavailable')
    try:
        from dotenv import load_dotenv
        # Do not interpolate secrets or emit parser diagnostics.
        import logging
        logging.getLogger('dotenv.main').disabled=True
        load_dotenv(args.env_file,override=False,interpolate=False)
        result=report(database=args.database,smtp=args.smtp_auth,hepaid=args.hepaid_read,dojah_direct=args.dojah_direct)
    except Exception:
        raise SystemExit('Preflight could not run. Check local dependencies and environment file privately.') from None
    print(json.dumps(result,indent=2))
    failed={'BLOCKED_MODE','MISSING','INVALID_CONFIGURATION','PROBE_FAILED','AUTH_REJECTED',
            'CONNECTED_SCHEMA_INCOMPLETE','CONNECTED_SCHEMA_VERSION_UNSUPPORTED'}
    if result['mode']!='SANDBOX' or any(isinstance(v,dict) and v['status'] in failed for v in result.values()):
        raise SystemExit(1)

if __name__=='__main__':
    main()
