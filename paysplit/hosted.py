"""Explicit hosted sandbox start; no provider operations or migrations on boot."""
import os
from .sandbox import check_configuration
from .auth import allowed_emails_from_env

def hosted_configuration():
    from psycopg.conninfo import conninfo_to_dict
    check_configuration()
    if os.environ.get('PAYSPLIT_PUBLIC_SANDBOX_ACK')!='1':
        raise ValueError('Public sandbox acknowledgment required')
    if not allowed_emails_from_env():
        raise ValueError('Invitation list required')
    dsn=conninfo_to_dict(os.environ['DATABASE_URL'])
    if (dsn.get('sslmode')!='verify-full' or not dsn.get('host')
        or ',' in dsn['host'] or not dsn.get('dbname')):
        raise ValueError('Direct PostgreSQL connection with verified TLS required')
    if os.environ.get('RENDER')=='true' and int(os.environ['SMTP_PORT']) in (25,465,587):
        raise ValueError('Free Render SMTP port is unsupported')
    port=int(os.environ.get('PORT','10000'))
    if not 1<=port<=65535:
        raise ValueError('Invalid listening port')
    return port

def main():
    import uvicorn
    try:
        port=hosted_configuration()
        from .api import app_from_env
        app=app_from_env()
    except Exception:
        raise SystemExit('Hosted sandbox startup blocked. Check private environment, TLS and migration.') from None
    # Use platform TLS termination. Do not accept arbitrary forwarded IPs.
    uvicorn.run(app,host='0.0.0.0',port=port,workers=1,proxy_headers=False,access_log=False)

if __name__=='__main__':
    main()
