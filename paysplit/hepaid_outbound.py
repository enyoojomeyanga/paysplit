"""Persistent outbound orchestration. Only a local synthetic transport can send.

The real HePaid adapter has no documented enforceable fee ceiling. No production
or external transfer can be initiated through this module. Only independently verified financial evidence can settle a transfer.
"""
import json
from .domain import DomainError,minor
from .hepaid_evidence import TransferExpectation,transfer_fields
from .hepaid_http import HePaidError
from .hepaid_authorizations import Authorizations

SCHEMA=(
"""CREATE TABLE IF NOT EXISTS hp_outbound(
 allocation_id TEXT PRIMARY KEY REFERENCES hp_intent(allocation_id),
 state TEXT NOT NULL CHECK(state IN ('ready','blocked_fee','uncertain','awaiting_event','review','done')),
 reason TEXT, observed_status TEXT, observed_fee BIGINT)""",
"""CREATE TABLE IF NOT EXISTS hp_fixture_transfer(
 reference TEXT PRIMARY KEY, body TEXT NOT NULL)""",
)

class LocalTransferGateway:
    """Test-only persistent synthetic transfer; no HTTP or real funds."""
    def __init__(self,store,fee_minor=25):
        self.store=store
        self.fee=minor(fee_minor,zero=True)
        self.timeout_after_commit=False
        self.calls=0

    def submit(self,expected,cap):
        if self.fee>cap:
            raise DomainError('FIXTURE_FEE_EXCEEDS_CAP')
        data={'id':'fixture-'+expected.reference,'reference':expected.reference,
              'mode':'Test','currency':'NGN','productId':expected.product_id,
              'organizationId':expected.organization_id,'amount':expected.amount_minor,
              'fee':self.fee,'status':'Pending','sourceWallet':expected.source_wallet,
              'recipient':{'bankCode':expected.bank_code,'accountNumber':expected.account_number,
                           'accountName':expected.account_name}}
        encoded=json.dumps(data,sort_keys=True)
        with self.store.tx() as c:
            old=c.execute('SELECT body FROM hp_fixture_transfer WHERE reference=?',(expected.reference,)).fetchone()
            if old:
                prior=json.loads(old['body'])
                if {k:v for k,v in prior.items() if k!='status'}!={k:v for k,v in data.items() if k!='status'}:
                    raise DomainError('FIXTURE_REFERENCE_CONFLICT')
                data=prior
            else:
                c.execute('INSERT INTO hp_fixture_transfer VALUES (?,?)',(expected.reference,encoded))
            self.calls+=1
        if self.timeout_after_commit:
            raise TimeoutError('Synthetic ambiguous outcome')
        return data

    def transfer(self,reference):
        with self.store.connect() as c:
            row=c.execute('SELECT body FROM hp_fixture_transfer WHERE reference=?',(reference,)).fetchone()
        if not row: raise HePaidError('not_found',404)
        return json.loads(row['body'])

    def fixture_status(self,reference,status):
        """Synthetic outcome only; cannot settle the financial ledger."""
        if status not in ('Pending','Processing','Succeeded','Failed','Reversed'):
            raise ValueError('Invalid fixture status')
        with self.store.tx() as c:
            row=self.store._one(c,'SELECT body FROM hp_fixture_transfer WHERE reference=?',(reference,))
            body=json.loads(row['body']); body['status']=status
            c.execute('UPDATE hp_fixture_transfer SET body=? WHERE reference=?',(json.dumps(body,sort_keys=True),reference))

class Outbound:
    def __init__(self,ledger,gateway=None,*,allow_fixture_dispatch=False):
        self.ledger,self.store,self.gateway=ledger,ledger.store,gateway
        if allow_fixture_dispatch and (type(gateway) is not LocalTransferGateway or gateway.store is not self.store):
            raise ValueError('Only explicit local fixture dispatch is supported')
        self.fixture_enabled=allow_fixture_dispatch

    def migrate(self):
        Authorizations(self.ledger).migrate()
        with self.store.tx() as c:
            for ddl in SCHEMA: c.execute(ddl)

    def _sync(self,c):
        c.execute("""UPDATE hp_outbound SET state='done',reason=NULL WHERE allocation_id IN
            (SELECT id FROM hp_allocation WHERE status IN ('successful','failed','reversed'))""")

    def _consent(self,c,row):
        if not row['eligible'] or not row['approved']: return False
        if row['mode']=='manual': return True
        policy=c.execute('SELECT * FROM hp_auto_policy WHERE user_id=? AND enabled=1',(row['user_id'],)).fetchone()
        if not policy or policy['effective_at']!=row['policy_effective_at']: return False
        # An edit after scheduling also invalidates remaining automatic dispatch.
        try:
            return Authorizations(self.ledger)._snapshot(c,row['user_id'],json.loads(policy['fee_caps']))==policy['snapshot']
        except DomainError:
            return False

    def _rows(self,c):
        return c.execute("""SELECT a.id,a.requested,a.fee_cap,a.destination_id,r.user_id,
             u.eligible,p.approved,p.bank_code,p.account_number,p.account_name,
             s.mode,s.policy_effective_at,b.reference AS wallet,b.product_id,b.organization_id
             FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id
             JOIN hp_run_consent s ON s.run_id=r.id JOIN users u ON u.id=r.user_id
             JOIN hp_wallet_binding b ON b.user_id=r.user_id
             JOIN hp_recipient p ON p.destination_id=a.destination_id AND p.user_id=r.user_id
             WHERE a.status='reserved' AND a.kind='beneficiary'
             ORDER BY r.cycle,a.position,a.id""").fetchall()

    def prepare(self,limit=20):
        if type(limit) is not int or not 1<=limit<=100: raise ValueError('Invalid limit')
        prepared=0
        with self.store.tx() as c:
            self._sync(c)
            for a in self._rows(c):
                if prepared>=limit: break
                if c.execute('SELECT 1 FROM hp_outbound WHERE allocation_id=?',(a['id'],)).fetchone(): continue
                if not self._consent(c,a): continue
                ref='hp-payout-'+a['id']
                old=c.execute('SELECT * FROM hp_intent WHERE allocation_id=?',(a['id'],)).fetchone()
                if old:
                    # Never dispatch an intent created outside this queue: it might
                    # already have reached an external system.
                    state,reason='review','PREEXISTING_INTENT'
                else:
                    c.execute('INSERT INTO hp_intent VALUES (?,?,?,?,?,NULL,NULL)',
                        (a['id'],ref,a['bank_code'],a['account_number'],a['account_name']))
                    state,reason=('ready',None) if self.fixture_enabled else ('blocked_fee','FEE_CEILING_UNVERIFIED')
                c.execute('INSERT INTO hp_outbound VALUES (?,?,?,NULL,NULL)',(a['id'],state,reason))
                prepared+=1
        return prepared

    def _expectation(self,c,aid):
        row=self.store._one(c,"""SELECT i.*,a.requested,a.fee_cap,b.reference AS wallet,b.product_id,b.organization_id
            FROM hp_intent i JOIN hp_allocation a ON a.id=i.allocation_id
            JOIN hp_run r ON r.id=a.run_id JOIN hp_wallet_binding b ON b.user_id=r.user_id
            WHERE i.allocation_id=?""",(aid,))
        return TransferExpectation(row['reference'],row['requested'],row['bank_code'],row['account_number'],
                                  row['account_name'],row['wallet'],row['product_id'],row['organization_id']),row['fee_cap']

    def dispatch_once(self):
        # Intentionally not a configurable switch for the real HTTP client.
        if not self.fixture_enabled or type(self.gateway) is not LocalTransferGateway:
            return False
        with self.store.tx() as c:
            self._sync(c)
            rows={a['id']:a for a in self._rows(c)}
            queue=c.execute("SELECT allocation_id FROM hp_outbound WHERE state='ready' ORDER BY allocation_id").fetchall()
            claim=None
            for q in queue:
                aid=q['allocation_id']; a=rows.get(aid)
                if not a or not self._consent(c,a):
                    c.execute("UPDATE hp_outbound SET state='review',reason='CONSENT_REVOKED' WHERE allocation_id=?",(aid,))
                    continue
                expected,cap=self._expectation(c,aid)
                if self.gateway.fee>cap:
                    c.execute("UPDATE hp_outbound SET state='blocked_fee',reason='FEE_EXCEEDS_CAP' WHERE allocation_id=?",(aid,))
                    continue
                # Commit uncertainty before any submission. No automatic replay,
                # even if a crash occurs between this commit and the remote call.
                c.execute("UPDATE hp_outbound SET state='uncertain',reason='SUBMISSION_OUTCOME_UNKNOWN' WHERE allocation_id=?",(aid,))
                claim=(aid,expected,cap)
                break
        if claim is None: return False
        aid,expected,cap=claim
        try:
            observed=self.gateway.submit(expected,cap)
            self._observe(aid,expected,cap,observed)
        except Exception:
            # Preserve reservation and uncertain state; only read verification follows.
            pass
        return True

    def _observe(self,aid,expected,cap,data):
        _,status,_,fee,_,_=transfer_fields(data,expected)
        with self.store.tx() as c:
            self._sync(c)
            current=self.store._one(c,'SELECT state FROM hp_outbound WHERE allocation_id=?',(aid,))
            if current['state']=='done': return
            if fee>cap:
                state,reason='review','FEE_EXCEEDS_CAP'
            else:
                state,reason='awaiting_event',None
            c.execute('UPDATE hp_outbound SET state=?,reason=?,observed_status=?,observed_fee=? WHERE allocation_id=?',
                      (state,reason,status,fee,aid))

    def reconcile(self,aid):
        """Read-only provider query; no synthetic webhook, no release or settlement."""
        with self.store.tx() as c:
            self._sync(c)
            row=self.store._one(c,'SELECT state FROM hp_outbound WHERE allocation_id=?',(aid,))
            if row['state'] not in ('uncertain','awaiting_event'): return row['state']
            expected,cap=self._expectation(c,aid)
        if self.gateway is None: return row['state']
        try:
            result=self.gateway.transfer(expected.reference)
            self._observe(aid,expected,cap,result)
        except HePaidError:
            # A missing provider record does not prove a prior request was unsent.
            pass
        with self.store.connect() as c:
            return self.store._one(c,'SELECT state FROM hp_outbound WHERE allocation_id=?',(aid,))['state']


def main():
    """Bounded local accounting/scheduling pass; performs no provider requests."""
    import argparse
    import os
    from .postgres import PostgresStore
    from .hepaid_ledger import WalletLedger
    parser=argparse.ArgumentParser(description='Schedule authorized sandbox runs and prepare outbound records')
    parser.add_argument('--sandbox-prepare-only',action='store_true',required=True)
    parser.add_argument('--limit',type=int,default=20)
    args=parser.parse_args()
    from .hepaid_sync import sync_mode
    if sync_mode()!='webhook' or not 1<=args.limit<=100 or os.environ.get('PAYSPLIT_AUTH_MODE')!='smtp' or os.environ.get('PAYSPLIT_LOCAL_ONLY')=='1' or os.environ.get('PAYSPLIT_DEV_TOKENS'):
        parser.error('Isolated sandbox credential configuration and limit 1–100 required')
    try:
        store=PostgresStore(os.environ['DATABASE_URL'],os.environ.get('PAYSPLIT_DB_SCHEMA','paysplit'))
        if store.health()!=1: raise RuntimeError('Migration required')
        with store.connect() as c:
            if c.execute('SELECT 1 FROM salary_receipts LIMIT 1').fetchone() or c.execute('SELECT 1 FROM collection_bindings LIMIT 1').fetchone():
                raise RuntimeError('Dedicated wallet database required')
        ledger=WalletLedger(store)
        worker=Outbound(ledger); worker.migrate()
        runs=Authorizations(ledger).schedule(args.limit)
        prepared=worker.prepare(args.limit)
        print('Authorized runs created:',len(runs),'Outbound records prepared:',prepared)
    except Exception:
        parser.exit(1,'Sandbox scheduling unavailable; inspect private configuration.\n')

if __name__=='__main__':
    main()
