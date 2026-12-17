"""Durable processing of authenticated HePaid events. No transfer dispatch.

A lease fences queue state changes; financial posting itself is idempotent.
A pending/review event never authorizes releasing an existing reservation.
"""
import json
import time
from uuid import uuid4
from .domain import DomainError
from .hepaid_http import HePaidError
from .hepaid_ledger import WalletLedger

SCHEMA="""CREATE TABLE IF NOT EXISTS hp_event_work(
 event_id TEXT PRIMARY KEY REFERENCES hepaid_inbox(event_id),
 state TEXT NOT NULL CHECK(state IN ('ready','leased','retry','review','done')),
 attempts BIGINT NOT NULL DEFAULT 0,
 due_at BIGINT NOT NULL DEFAULT 0, lease_token TEXT, lease_until BIGINT,
 reason TEXT,
 CHECK((state='leased' AND lease_token IS NOT NULL AND lease_until IS NOT NULL)
 OR (state<>'leased' AND lease_token IS NULL AND lease_until IS NULL)))"""

class EventWorker:
    def __init__(self,ledger,client,*,clock=time.time,lease_seconds=90,max_attempts=5):
        if type(lease_seconds) is not int or not 1<=lease_seconds<=3600 or type(max_attempts) is not int or not 1<=max_attempts<=20:
            raise ValueError('Invalid worker settings')
        if ledger.reconciliation: raise ValueError('Signed-event worker prohibited in reconciliation mode')
        self.ledger,self.store,self.client=ledger,ledger.store,client
        self.clock,self.lease_seconds,self.max_attempts=clock,lease_seconds,max_attempts

    def migrate(self):
        self.ledger.migrate()
        with self.store.tx() as c:
            c.execute(SCHEMA)

    def claim(self):
        now=int(self.clock())
        with self.store.tx() as c:
            c.execute("""INSERT OR IGNORE INTO hp_event_work(event_id,state)
                SELECT event_id,'ready' FROM hepaid_inbox WHERE state='pending_review'""")
            c.execute("""UPDATE hp_event_work SET state=CASE WHEN attempts>=? THEN 'review' ELSE 'retry' END,
              reason='LEASE_EXPIRED',lease_token=NULL,lease_until=NULL,due_at=?
              WHERE state='leased' AND lease_until<=?""",(self.max_attempts,now,now))
            row=c.execute("""SELECT event_id,attempts FROM hp_event_work
                WHERE state IN ('ready','retry') AND due_at<=? ORDER BY due_at,event_id LIMIT 1""",(now,)).fetchone()
            if not row: return None
            token=uuid4().hex
            c.execute("UPDATE hp_event_work SET state='leased',attempts=attempts+1,lease_token=?,lease_until=? WHERE event_id=?",
                      (token,now+self.lease_seconds,row['event_id']))
            return row['event_id'],token,row['attempts']+1

    def finish(self,claim,state,reason=None):
        eid,token,attempt=claim
        now=int(self.clock())
        if state=='retry' and attempt>=self.max_attempts: state='review'
        with self.store.tx() as c:
            row=c.execute('SELECT state,lease_token,lease_until FROM hp_event_work WHERE event_id=?',(eid,)).fetchone()
            if not row or row['state']!='leased' or row['lease_token']!=token or row['lease_until']<=now: return False
            c.execute('UPDATE hp_event_work SET state=?,reason=?,due_at=?,lease_token=NULL,lease_until=NULL WHERE event_id=?',
                      (state,reason,now+min(300,2**attempt) if state=='retry' else now,eid))
            return True

    def process(self,eid):
        with self.store.connect() as c:
            event=self.store._one(c,'SELECT event_type,payload FROM hepaid_inbox WHERE event_id=?',(eid,))
            data=json.loads(event['payload'])['data']
            kind=event['event_type']
            if kind=='wallet.credited':
                wallet=data.get('wallet')
                ref=wallet.get('reference') if isinstance(wallet,dict) else None
                row=c.execute('SELECT user_id FROM hp_wallet_binding WHERE reference=?',(ref,)).fetchone()
                if not row: raise DomainError('UNKNOWN_WALLET_BINDING')
                target=(row['user_id'],)
            elif kind in ('transfer.succeeded','transfer.failed','transfer.reversed'):
                row=c.execute("""SELECT r.user_id,i.allocation_id FROM hp_intent i
                  JOIN hp_allocation a ON a.id=i.allocation_id JOIN hp_run r ON r.id=a.run_id
                  WHERE i.reference=?""",(data.get('reference'),)).fetchone()
                if not row: raise DomainError('UNKNOWN_TRANSFER_INTENT')
                target=(row['user_id'],row['allocation_id'])
            else:
                raise DomainError('MANUAL_EVENT_REVIEW_REQUIRED')
        if kind=='wallet.credited':
            self.ledger.credit(self.client,eid,*target)
        else:
            self.ledger.outcome(self.client,eid,*target)

    def work_once(self):
        claim=self.claim()
        if claim is None: return False
        try:
            self.process(claim[0])
        except HePaidError as exc:
            retry=exc.code in ('transport_outcome_unknown','rate_limited','provider_unavailable') or (exc.status is not None and exc.status>=500)
            self.finish(claim,'retry' if retry else 'review','PROVIDER_UNAVAILABLE' if retry else 'PROVIDER_EVIDENCE_REVIEW')
        except (DomainError,ValueError,TypeError,KeyError):
            self.finish(claim,'review','EVENT_REQUIRES_REVIEW')
        except Exception:
            self.finish(claim,'retry','PROCESSING_UNAVAILABLE')
        else:
            self.finish(claim,'done')
        return True


def main():
    """Explicit sandbox command. Processes stored events only; no payout dispatch."""
    import argparse
    import os
    from .postgres import PostgresStore
    from .hepaid_http import HePaidHTTP
    parser=argparse.ArgumentParser(description='Process authenticated HePaid sandbox inbox')
    parser.add_argument('--sandbox-review',action='store_true',required=True)
    parser.add_argument('--limit',type=int,default=20)
    args=parser.parse_args()
    from .hepaid_sync import sync_mode
    if sync_mode()!='webhook' or not 1<=args.limit<=100 or os.environ.get('PAYSPLIT_AUTH_MODE')!='smtp':
        parser.error('Sandbox credential mode and a limit of 1–100 required')
    try:
        store=PostgresStore(os.environ['DATABASE_URL'],os.environ.get('PAYSPLIT_DB_SCHEMA','paysplit'))
        if store.health()!=1:
            raise RuntimeError('Migration required')
        with store.connect() as c:
            if c.execute('SELECT 1 FROM salary_receipts LIMIT 1').fetchone() or c.execute('SELECT 1 FROM collection_bindings LIMIT 1').fetchone():
                raise RuntimeError('Dedicated wallet-mode database required')
        worker=EventWorker(WalletLedger(store),HePaidHTTP.from_env())
        worker.migrate()
        count=0
        while count<args.limit and worker.work_once():
            count+=1
        print('Inbox attempts processed:',count)
    except Exception:
        parser.exit(1,'Sandbox worker unavailable; inspect private configuration.\\n')

if __name__=='__main__':
    main()
