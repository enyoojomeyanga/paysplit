"""Sandbox API reconciliation. No webhook signatures, no transfer submission.

Only database-bound wallets and persisted transfer intents are queried.
The statement is discovery evidence; an independent verification is required
for every new top-up. The shared ledger commits the evidence and posting in one
transaction. All checkpoints, retry state and leases survive a restart.
"""
import json
import hashlib
import time
from dataclasses import asdict
from datetime import datetime,timezone
from uuid import uuid4
from .administration import audit
from .domain import DomainError
from .hepaid_http import HePaidError
from .hepaid_evidence import (AccountExpectation,TransferExpectation,
    account_matches, review_api_credit,review_api_transfer,require,obj,minor,text,timestamp)

SCHEMA=(
"""CREATE TABLE IF NOT EXISTS hp_poll_control(
 id BIGINT PRIMARY KEY CHECK(id=1), activated_at BIGINT NOT NULL,
 lease_token TEXT, lease_until BIGINT NOT NULL DEFAULT 0,
 last_started BIGINT, last_finished BIGINT, last_result TEXT NOT NULL DEFAULT 'not_run')""",
"""CREATE TABLE IF NOT EXISTS hp_poll_checkpoint(
 user_id TEXT PRIMARY KEY REFERENCES hp_wallet_binding(user_id),
 state TEXT NOT NULL DEFAULT 'scanning' CHECK(state IN ('scanning','ready','retry','review')),
 next_page BIGINT NOT NULL DEFAULT 1, page_size BIGINT, scan_head TEXT, scan_total BIGINT,
 last_attempt BIGINT NOT NULL DEFAULT 0,last_success BIGINT,
 due_at BIGINT NOT NULL DEFAULT 0, attempts BIGINT NOT NULL DEFAULT 0, reason TEXT, requested_at BIGINT)""",
"""CREATE TABLE IF NOT EXISTS hp_reconciliation_candidate(
 user_id TEXT NOT NULL REFERENCES hp_wallet_binding(user_id),
 movement_id TEXT NOT NULL, reference TEXT NOT NULL,
 amount BIGINT NOT NULL CHECK(amount>=0), fee BIGINT NOT NULL CHECK(fee>=0),
 created_at TEXT NOT NULL, receipt_id TEXT REFERENCES hp_credit(id),
 PRIMARY KEY(user_id,movement_id), UNIQUE(user_id,reference))""",
"""CREATE TABLE IF NOT EXISTS hp_api_evidence(
 evidence_key TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('credit','transfer')),
 user_id TEXT NOT NULL REFERENCES hp_wallet_binding(user_id),
 subject TEXT NOT NULL, evidence TEXT NOT NULL, observed_at BIGINT NOT NULL)""",
"""CREATE TABLE IF NOT EXISTS hp_transfer_poll(
 allocation_id TEXT PRIMARY KEY REFERENCES hp_intent(allocation_id),
 checked_at BIGINT NOT NULL, reason TEXT, observed_status TEXT, provider_id TEXT NOT NULL, observed_fee BIGINT NOT NULL)""",
"""CREATE TABLE IF NOT EXISTS hp_reconciliation_run(
 id TEXT PRIMARY KEY, started_at BIGINT NOT NULL, finished_at BIGINT,
 result TEXT NOT NULL, requests BIGINT NOT NULL DEFAULT 0, wallets BIGINT NOT NULL DEFAULT 0,
 ready BIGINT NOT NULL DEFAULT 0)""",
)
TABLES=('hp_poll_control','hp_poll_checkpoint','hp_reconciliation_candidate',
        'hp_api_evidence','hp_transfer_poll','hp_reconciliation_run')

class BudgetExhausted(Exception): pass
class LostLease(Exception): pass

def page_fields(data,page,size):
    data=obj(data)
    items=data.get('items')
    total=data.get('totalCount')
    require(type(data.get('page')) is int and data['page']==page
            and type(data.get('pageSize')) is int and data['pageSize']==size
            and type(total) is int and 0<=total<=10_000_000
            and isinstance(items,list) and len(items)==min(size,max(0,total-(page-1)*size)),
            'invalid_statement_page')
    ids=[text(obj(item).get('id')) for item in items]
    require(len(set(ids))==len(ids),'duplicate_statement_movement')
    return items,total

def expected_wallet(row):
    return AccountExpectation('wallet',row['reference'],row['provider_id'],row['user_id'],
                              row['product_id'],row['organization_id'])

class Reconciliation:
    def __init__(self,ledger,client,*,product_id,organization_id,page_size=25,
                 request_limit=60,clock=time.time,monotonic=time.monotonic,sleep=time.sleep):
        if not ledger.reconciliation: raise ValueError('Explicit reconciliation ledger required')
        self.ledger,self.store,self.client=ledger,ledger.store,client
        for v in (product_id,organization_id): self.store._identifier(v)
        if type(page_size) is not int or not 1<=page_size<=100 or type(request_limit) is not int or not 5<=request_limit<=60:
            raise ValueError('Invalid polling settings')
        self.product_id,self.organization_id=product_id,organization_id
        self.page_size,self.request_limit=page_size,request_limit
        self.clock,self.monotonic,self.sleep=clock,monotonic,sleep
        self.token=None
        self.requests=0
        self.next_request=0

    def now(self): return int(self.clock())

    def migrate(self):
        # The caller initializes the existing ledger and outbound schemas.
        with self.store.tx() as c:
            for ddl in SCHEMA: c.execute(ddl)
            c.execute('INSERT OR IGNORE INTO hp_poll_control(id,activated_at) VALUES (1,?)',(self.now(),))

    def _fence(self,c,*,renew=False):
        row=self.store._one(c,'SELECT lease_token,lease_until FROM hp_poll_control WHERE id=1')
        if not self.token or row['lease_token']!=self.token or row['lease_until']<=self.now():
            raise LostLease()
        if renew:
            c.execute('UPDATE hp_poll_control SET lease_until=? WHERE id=1',(self.now()+180,))

    def _claim(self):
        now=self.now()
        with self.store.tx() as c:
            row=self.store._one(c,'SELECT * FROM hp_poll_control WHERE id=1')
            if row['lease_until']>now: return False
            self.token=uuid4().hex
            # All expired running entries indicate a terminated process.
            c.execute("UPDATE hp_reconciliation_run SET result='interrupted',finished_at=? WHERE result='running'",(now,))
            c.execute("UPDATE hp_poll_control SET lease_token=?,lease_until=?,last_started=?,last_result='running' WHERE id=1",
                      (self.token,now+180,now))
            c.execute("INSERT INTO hp_reconciliation_run(id,started_at,result) VALUES (?,?,'running')",(self.token,now))
            return True

    def _finish(self,result,wallets,ready):
        with self.store.tx() as c:
            self._fence(c)
            c.execute('UPDATE hp_reconciliation_run SET finished_at=?,result=?,requests=?,wallets=?,ready=? WHERE id=?',
                      (self.now(),result,self.requests,wallets,ready,self.token))
            c.execute('UPDATE hp_poll_control SET lease_token=NULL,lease_until=0,last_finished=?,last_result=? WHERE id=1',
                      (self.now(),result))
        self.token=None

    def call(self,method,*args):
        # One request per second, at most 60 per invocation. Only one worker
        # holds the lease; no provider calls occur under a financial write lock.
        if self.requests>=self.request_limit: raise BudgetExhausted()
        wait=self.next_request-self.monotonic()
        if wait>0: self.sleep(wait)
        with self.store.tx() as c: self._fence(c,renew=True)
        self.requests+=1
        self.next_request=self.monotonic()+1
        return getattr(self.client,method)(*args)

    def verify(self,reference): return self.call('verify',reference)
    def transfer(self,reference): return self.call('transfer',reference)

    def _record(self,c,kind,user,subject,evidence):
        # Deliberately retain only normalized financial evidence, not raw
        # provider response, sender details, credentials or bank account data.
        data=json.dumps(asdict(evidence),sort_keys=True,separators=(',',':'))
        key=hashlib.sha256(json.dumps([kind,user,subject,data]).encode()).hexdigest()
        c.execute('INSERT OR IGNORE INTO hp_api_evidence VALUES (?,?,?,?,?,?)',
                  (key,kind,user,subject,data,self.now()))

    def _candidate(self,expected,movement):
        user=expected.customer_id
        mid=text(movement.get('id')); ref=text(movement.get('reference'))
        # Reject malformed refs before passing to transport.
        from .hepaid_contract import verify_transaction_url
        verify_transaction_url(ref)
        amount=minor(movement.get('amount')); fee=minor(movement.get('fee'))
        created=timestamp(movement.get('createdAt')).astimezone(timezone.utc).isoformat()
        require(datetime.fromisoformat(created).timestamp()<=self.now()+300,'future_statement_movement')
        values=(mid,ref,amount,fee,created)
        with self.store.tx() as c:
            self._fence(c)
            rows=c.execute('SELECT * FROM hp_reconciliation_candidate WHERE user_id=? AND (movement_id=? OR reference=?)',
                           (user,mid,ref)).fetchall()
            if rows:
                require(len(rows)==1 and tuple(rows[0][k] for k in ('movement_id','reference','amount','fee','created_at'))==values,
                        'statement_movement_conflict')
                if rows[0]['receipt_id']: return
            else:
                c.execute('INSERT INTO hp_reconciliation_candidate VALUES (?,?,?,?,?,?,NULL)',(user,*values))
        evidence=review_api_credit(self,movement,expected)
        with self.store.tx() as c:
            self._fence(c)
            self.store._eligible(c,user)
            receipt=self.ledger._apply_credit(c,user,expected,evidence)
            self._record(c,'credit',user,mid,evidence)
            c.execute('UPDATE hp_reconciliation_candidate SET receipt_id=? WHERE user_id=? AND movement_id=?',
                      (receipt,user,mid))

    def _movement(self,expected,movement):
        if movement.get('type')=='TopUp':
            self._candidate(expected,movement)
            return
        # Never transform withdrawals, credit-from-balance or corrections into
        # salary. Only known transfer intents explain outgoing statement rows.
        if movement.get('type') in ('Withdrawal','WithdrawalReturned','WithdrawalReversed'):
            with self.store.connect() as c:
                known=c.execute("""SELECT a.requested,a.status,i.actual_fee,t.observed_fee,t.observed_status
                    FROM hp_intent i JOIN hp_allocation a ON a.id=i.allocation_id
                    JOIN hp_run r ON r.id=a.run_id LEFT JOIN hp_transfer_poll t ON t.allocation_id=i.allocation_id
                    WHERE r.user_id=? AND i.reference=?""",
                    (expected.customer_id,movement.get('reference'))).fetchone()
            if known:
                # Statement movement is not settlement authority: insist on an
                # independently observed fee and exact signed principal/fee.
                fee=known['actual_fee'] if known['actual_fee'] is not None else known['observed_fee']
                if fee is not None:
                    kind=movement['type']; amount=movement.get('amount')
                    expected_amount={'Withdrawal':-(known['requested']+fee),
                        'WithdrawalReturned':known['requested']+fee,'WithdrawalReversed':known['requested']}[kind]
                    require(type(amount) is int and amount==expected_amount,'withdrawal_statement_mismatch')
                    if kind=='WithdrawalReturned': require(known['status']=='failed','withdrawal_statement_mismatch')
                    if kind=='WithdrawalReversed': require(known['status']=='reversed','withdrawal_statement_mismatch')
                    return
        raise HePaidError('unsupported_wallet_movement')

    def _transfers(self,expected):
        user=expected.customer_id
        with self.store.connect() as c:
            # Never poll never-submitted blocked-fee intent as if it existed.
            # Monitor successful transfers as well as uncertain submitted ones:
            # a later bank reversal may change a previously terminal status.
            rows=c.execute("""SELECT i.*,a.requested,a.fee_cap,a.status,
                COALESCE(t.checked_at,0) AS checked_at
                FROM hp_intent i JOIN hp_allocation a ON a.id=i.allocation_id
                JOIN hp_run r ON r.id=a.run_id LEFT JOIN hp_outbound o ON o.allocation_id=i.allocation_id
                LEFT JOIN hp_transfer_poll t ON t.allocation_id=i.allocation_id
                WHERE r.user_id=? AND (a.status='successful' OR
                (a.status='reserved' AND (i.provider_id IS NOT NULL OR o.state IN ('uncertain','awaiting_event','review'))))
                AND (t.checked_at IS NULL OR t.checked_at<=?)
                ORDER BY COALESCE(t.checked_at,0),i.allocation_id LIMIT 20""",
                (user,self.now()-30)).fetchall()
        for a in rows:
            e=TransferExpectation(a['reference'],a['requested'],a['bank_code'],a['account_number'],
                                  a['account_name'],expected.reference,expected.product_id,expected.organization_id)
            evidence=review_api_transfer(self,e)
            with self.store.tx() as c:
                self._fence(c)
                prior=c.execute('SELECT provider_id,observed_fee FROM hp_transfer_poll WHERE allocation_id=?',(a['allocation_id'],)).fetchone()
                if prior and (prior['provider_id'],prior['observed_fee'])!=(evidence.provider_id,evidence.fee_minor):
                    raise DomainError('TRANSFER_EVIDENCE_CONFLICT')
                if evidence.fee_minor>a['fee_cap'] or a['provider_id'] and a['provider_id']!=evidence.provider_id:
                    raise DomainError('TRANSFER_EVIDENCE_CONFLICT')
                if evidence.status in ('Pending','Processing'):
                    if a['status']!='reserved': raise DomainError('TERMINAL_OUTCOME_CONFLICT')
                else:
                    self.ledger._apply_outcome(c,user,a['allocation_id'],e,evidence)
                self._record(c,'transfer',user,a['allocation_id'],evidence)
                c.execute("""INSERT INTO hp_transfer_poll VALUES (?,?,NULL,?,?,?)
                    ON CONFLICT(allocation_id) DO UPDATE SET checked_at=excluded.checked_at,
                    reason=NULL,observed_status=excluded.observed_status""",
                    (a['allocation_id'],self.now(),evidence.status,evidence.provider_id,evidence.fee_minor))

    def _head(self,expected):
        items,total=page_fields(self.call('wallet_movements',expected.reference,1,self.page_size),1,self.page_size)
        return items,total,(items[0]['id'] if items else '')

    def _scan(self,row):
        user=row['user_id']; expected=expected_wallet(row)
        require((expected.product_id,expected.organization_id)==(self.product_id,self.organization_id),'configured_scope_mismatch')
        account_matches(self.call('wallet',expected.reference),expected)
        self._transfers(expected)
        first,total,head=self._head(expected)
        page=row['next_page']
        if (row['page_size'],row['scan_head'],row['scan_total'])!=(self.page_size,head,total):
            page=1
        with self.store.tx() as c:
            self._fence(c)
            c.execute('UPDATE hp_poll_checkpoint SET next_page=?,page_size=?,scan_head=?,scan_total=? WHERE user_id=?',
                      (page,self.page_size,head,total,user))
        # Process at most one statement page per wallet per round. The durable
        # cursor avoids repeatedly exhausting the budget on the largest wallet.
        if page==1: items=first
        else:
            items,page_total=page_fields(self.call('wallet_movements',expected.reference,page,self.page_size),page,self.page_size)
            if page_total!=total: raise HePaidError('statement_changed')
        for movement in items: self._movement(expected,movement)
        # Detect inserts/removals at the head before checkpoint advancement.
        _,new_total,new_head=self._head(expected)
        if (new_total,new_head)!=(total,head):
            with self.store.tx() as c:
                self._fence(c)
                c.execute('UPDATE hp_poll_checkpoint SET next_page=1,scan_head=NULL,scan_total=NULL WHERE user_id=?',(user,))
            return False
        if page*self.page_size<total:
            with self.store.tx() as c:
                self._fence(c)
                c.execute('UPDATE hp_poll_checkpoint SET next_page=?,attempts=0,reason=NULL WHERE user_id=?',(page+1,user))
            return False
        # Confirm wallet ownership and total backed funds immediately before
        # enabling allocations. In-transit provider funds are still represented
        # by local reservations. No unexplained wallet balance is spendable.
        wallet=account_matches(self.call('wallet',expected.reference),expected)
        balance=obj(wallet.get('balance'))
        available=minor(balance.get('available')); in_transit=minor(balance.get('inTransit'))
        backed=available+in_transit
        with self.store.tx() as c:
            self._fence(c)
            self.store._eligible(c,user)
            b=self.ledger._binding(c,user)
            require(expected_wallet(b)==expected,'provider_owner_mismatch')
            local=sum(self.store._balance(c,a['id']) for a in c.execute('SELECT id FROM accounts WHERE user_id=?',(user,)))
            require(local==backed and in_transit<=self.store._balance(c,'reserved:'+user),'wallet_balance_mismatch')
            pending=c.execute('SELECT 1 FROM hp_reconciliation_candidate WHERE user_id=? AND receipt_id IS NULL LIMIT 1',(user,)).fetchone()
            require(pending is None,'unverified_statement_candidate')
            c.execute("""UPDATE hp_poll_checkpoint SET state='ready',last_success=?,next_page=1,
                scan_head=NULL,scan_total=NULL,attempts=0,reason=NULL,due_at=0 WHERE user_id=?""",(self.now(),user))
            # A terminal transfer may have unblocked remaining rules. Resume
            # only after the complete statement and backed balance are verified.
            for run in c.execute("SELECT DISTINCT r.id FROM hp_run r JOIN hp_allocation a ON a.run_id=r.id WHERE r.user_id=? AND a.status='waiting'",(user,)).fetchall():
                self.ledger._advance(c,run['id'])
        return True

    def _error(self,user,transient,reason):
        with self.store.tx() as c:
            self._fence(c)
            attempts=self.store._one(c,'SELECT attempts FROM hp_poll_checkpoint WHERE user_id=?',(user,))[0]+1
            # Bounded backoff; operator may ask for an earlier retry. No
            # financial effects or candidate conflicts are cleared by retry.
            delay=min(900,30*2**min(attempts-1,5)) if transient else 300
            jitter=int(hashlib.sha256((user+str(attempts)).encode()).hexdigest()[:2],16)%10
            c.execute('UPDATE hp_poll_checkpoint SET state=?,reason=?,attempts=?,due_at=? WHERE user_id=?',
                      ('retry' if transient else 'review',reason,attempts,self.now()+delay+jitter,user))

    def run(self,limit=20):
        if type(limit) is not int or not 1<=limit<=100: raise ValueError('Invalid limit')
        if not self._claim(): return {'status':'busy','wallets':0,'ready':0,'requests':0}
        self.requests=0
        wallets=ready=0
        result='complete'
        try:
            # Explicitly authenticate the product scope before any wallet read.
            p=obj(self.call('product'))
            require(p.get('mode')=='Test' and p.get('productId')==self.product_id and
                    p.get('organizationId')==self.organization_id,'configured_scope_mismatch')
            with self.store.tx() as c:
                self._fence(c)
                c.execute('INSERT OR IGNORE INTO hp_poll_checkpoint(user_id) SELECT user_id FROM hp_wallet_binding')
                rows=c.execute("""SELECT p.*,b.reference,b.provider_id,b.product_id,b.organization_id
                    FROM hp_poll_checkpoint p JOIN hp_wallet_binding b ON b.user_id=p.user_id JOIN users u ON u.id=p.user_id
                    WHERE u.eligible=1 AND p.due_at<=? ORDER BY p.last_attempt,p.user_id LIMIT ?""",(self.now(),limit)).fetchall()
            for row in rows:
                user=row['user_id']
                with self.store.tx() as c:
                    self._fence(c)
                    c.execute("UPDATE hp_poll_checkpoint SET state='scanning',last_attempt=? WHERE user_id=?",(self.now(),user))
                wallets+=1
                try:
                    if self._scan(row): ready+=1
                    else: result='incomplete'
                except BudgetExhausted:
                    result='incomplete'; break
                except HePaidError as exc:
                    transient=exc.status in (408,429) or (exc.status is not None and exc.status>=500) or exc.code in ('transport_outcome_unknown','rate_limited','statement_changed')
                    # Expose only our fixed internal diagnostic codes.
                    known={'provider_evidence_mismatch','statement_payment_mismatch','unknown_wallet_payment_source',
                        'wallet_withdrawal_authority_unconfirmed','wallet_balance_mismatch','statement_movement_conflict',
                        'unsupported_wallet_movement','withdrawal_statement_mismatch','configured_scope_mismatch','invalid_statement_page',
                        'unknown_fee_payer','credit_refund_requires_review','future_statement_movement',
                        'invalid_evidence','invalid_money','unverified_statement_candidate','statement_changed'}
                    reason='PROVIDER_RETRY' if transient else exc.code.upper() if exc.code in known else 'PROVIDER_EVIDENCE_REVIEW'
                    self._error(user,transient,reason)
                    result='incomplete'
                    if exc.status in (401,403,429) or exc.code=='rate_limited': break
                except (DomainError,ValueError,KeyError,TypeError):
                    self._error(user,False,'FINANCIAL_REVIEW_REQUIRED'); result='incomplete'
        except BudgetExhausted: result='incomplete'
        except HePaidError:
            result='provider_unavailable'
            # Invalidate old successful freshness when configured scope cannot
            # be established. A future successful full scan restores it.
            with self.store.tx() as c:
                self._fence(c)
                c.execute("UPDATE hp_poll_checkpoint SET state='retry',reason='PRODUCT_SCOPE_UNAVAILABLE'")
        except LostLease:
            self.token=None
            return {'status':'lease_lost','wallets':wallets,'ready':ready,'requests':self.requests}
        except Exception:
            result='worker_error'
            raise
        finally:
            if self.token:
                try: self._finish(result,wallets,ready)
                except LostLease: self.token=None; result='lease_lost'
        return {'status':result,'wallets':wallets,'ready':ready,'requests':self.requests}

def request_sync(store,admin,user):
    """Authorized request only prioritizes the existing worker; no API or ledger write."""
    now=int(time.time())
    with store.tx() as c:
        store._one(c,'SELECT id FROM administrators WHERE id=? AND active=1',(admin,))
        store._one(c,'SELECT user_id FROM hp_wallet_binding WHERE user_id=?',(user,))
        c.execute('INSERT OR IGNORE INTO hp_poll_checkpoint(user_id) VALUES (?)',(user,))
        row=store._one(c,'SELECT requested_at FROM hp_poll_checkpoint WHERE user_id=?',(user,))
        if row['requested_at'] is not None and now-row['requested_at']<30:
            return {'status':'already_queued'}
        c.execute('UPDATE hp_poll_checkpoint SET due_at=0,last_attempt=0,requested_at=? WHERE user_id=?',(now,user))
        audit(c,'admin',admin,'hp_reconciliation_requested',user)
    return {'status':'queued'}
