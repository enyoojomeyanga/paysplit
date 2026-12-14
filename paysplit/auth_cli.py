"""Create a sandbox administrator without secrets in command arguments."""
import getpass
import os
from .auth import Auth, allowed_emails_from_env
from .mailer import SMTPMailer
from .postgres import PostgresStore

def main():
    store=PostgresStore(os.environ['DATABASE_URL'],os.environ.get('PAYSPLIT_DB_SCHEMA','paysplit'))
    if store.health()!=1:
        raise RuntimeError('Run database migration first')
    auth=Auth(store,SMTPMailer.from_env(),allowed_emails=allowed_emails_from_env())
    auth.migrate()
    email=input('Administrator email: ').strip()
    first=input('First name: ').strip()
    last=input('Last name: ').strip()
    password=getpass.getpass('Password (minimum 15 characters): ')
    if password!=getpass.getpass('Confirm password: '):
        raise SystemExit('Passwords do not match')
    try:
        auth.provision_admin(email,first,last,password)
    except Exception:
        raise SystemExit('Administrator setup failed; inspect configuration privately.') from None
    print('Administrator created; check email or use resend verification.')

if __name__=='__main__':
    main()
