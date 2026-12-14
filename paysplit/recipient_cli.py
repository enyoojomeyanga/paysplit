"""Private operator-only bank enquiry; disabled unless free access was confirmed.

Do not run against a live account. The customer's bank details are entered
locally, never supplied as command-line arguments or written to console logs.
No transfer is created, and the customer must still confirm the resolved tuple.
"""
import argparse
import getpass
import os
from pathlib import Path

from .sandbox import check_configuration
from .postgres import PostgresStore
from .hepaid_ledger import WalletLedger
from .hepaid_http import HePaidHTTP
from .hepaid_authorizations import Authorizations
from .domain import DomainError

def resolve_once(ledger,client,user,destination,bank,number):
    store=ledger.store
    HePaidHTTP._bank_fields(bank,number)
    with store.connect() as c:
        store._eligible(c,user)
        store._one(c,"""SELECT d.id FROM destinations d
            LEFT JOIN hp_destination_details m ON m.destination_id=d.id
            WHERE d.id=? AND d.user_id=? AND d.kind='beneficiary'
            AND COALESCE(m.archived,0)=0""",(destination,user))
        old=c.execute('SELECT * FROM hp_recipient WHERE destination_id=? AND user_id=?',(destination,user)).fetchone()
        if old:
            if (old['bank_code'],old['account_number'])!=(bank,number):
                raise DomainError('RECIPIENT_CHANGE_REQUIRES_NEW_DESTINATION')
            return 'Existing recipient evidence; no external request made.'
    Authorizations(ledger).resolve(client,user,destination,bank,number)
    return 'Recipient evidence stored. Customer approval is still required.'

def main():
    parser=argparse.ArgumentParser(description='Private sandbox beneficiary verification')
    parser.add_argument('--env-file',required=True)
    parser.add_argument('--confirmed-free-sandbox-lookup',action='store_true')
    args=parser.parse_args()
    if not args.confirmed_free_sandbox_lookup:
        parser.error('Confirm this exact lookup is free in your test product before enabling it.')
    if not Path(args.env_file).is_file(): parser.error('Environment file unavailable.')
    from dotenv import load_dotenv
    load_dotenv(args.env_file,override=False)
    try:
        check_configuration()
        store=PostgresStore(os.environ['DATABASE_URL'],os.environ.get('PAYSPLIT_DB_SCHEMA','paysplit'))
        if store.health()!=1: raise RuntimeError('Migration required')
        user=input('Customer reference: ').strip()
        destination=input('Beneficiary destination reference: ').strip()
        bank=input('Verified bank code: ').strip()
        number=getpass.getpass('Authorized sandbox account number (hidden): ')
        if input('Type VERIFY to perform one test lookup: ')!='VERIFY':
            print('Cancelled; no provider call made.')
            return
        print(resolve_once(WalletLedger(store),HePaidHTTP.from_env(),user,destination,bank,number))
    except (Exception,KeyboardInterrupt):
        raise SystemExit('Lookup unavailable or rejected. Inspect configuration privately; do not blindly retry.') from None

if __name__=='__main__':
    main()
