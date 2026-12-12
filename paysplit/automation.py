"""Local-only durable scheduler and payout worker. No external financial APIs.

A payout_jobs row and dispatch_queue row are written in the same transaction as
its ledger reservation. A lease fences local commits, not remote side effects.
Unknown/expired dispatches are verification-only; never blindly sent again.
"""
from dataclasses import dataclass
from time import time
from uuid import uuid4
from .domain import DomainError
from .store import Store

@dataclass(frozen=True)
class Job:
    id: str
    key: str
    destination: str
    amount_minor: int
    mode: str
    attempt: int
    token: str

@dataclass(frozen=True)
class Outcome:
    # not_sent means authoritative proof no request was submitted, NOT a timeout.
    status: str
    reference: str | None = None

class LocalFixtureProvider:
    """Explicitly synthetic, persistent across process restarts. Never moves money."""
    def __init__(self, store: Store):
        self.store = store
        with store.tx() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS local_provider_results(
                       key TEXT PRIMARY KEY, destination TEXT NOT NULL, amount INTEGER NOT NULL,
                       reference TEXT NOT NULL UNIQUE)''')

    def dispatch(self, job: Job) -> Outcome:
        with self.store.tx() as c:
            ref='local-'+job.id
            c.execute('INSERT OR IGNORE INTO local_provider_results VALUES (?,?,?,?)',
                      (job.key,job.destination,job.amount_minor,ref))
            row=c.execute('SELECT * FROM local_provider_results WHERE key=?',(job.key,)).fetchone()
            if (row['destination'],row['amount'])!=(job.destination,job.amount_minor):
                raise DomainError('FIXTURE_KEY_CONFLICT')
            return Outcome('settled',row['reference'])

    def verify(self, job: Job) -> Outcome:
        with self.store.connect() as c:
            row=c.execute('SELECT * FROM local_provider_results WHERE key=?',(job.key,)).fetchone()
            if row is None: return Outcome('unknown')
            if (row['destination'],row['amount'])!=(job.destination,job.amount_minor):
                raise DomainError('FIXTURE_KEY_CONFLICT')
            return Outcome('settled',row['reference'])

class Automation:
    def __init__(self, store: Store, *, clock=time, lease_seconds=30, max_attempts=6):
        if type(lease_seconds) is not int or not 1<=lease_seconds<=3600: raise ValueError('invalid lease')
        if type(max_attempts) is not int or not 1<=max_attempts<=20: raise ValueError('invalid attempt budget')
        self.store=store; self.clock=clock; self.lease_seconds=lease_seconds; self.max_attempts=max_attempts

    def _now(self): return int(self.clock())

    def schedule(self, limit=100):
        """Scan confirmed receipts, not expected dates; also resume eligible interrupted runs."""
        if type(limit) is not int or not 1<=limit<=1000: raise ValueError('invalid limit')
        with self.store.connect() as c:
            receipts=c.execute('''SELECT s.id,s.user_id FROM salary_receipts s JOIN users u ON u.id=s.user_id
                WHERE u.eligible=1 AND NOT EXISTS(SELECT 1 FROM runs r WHERE r.user_id=s.user_id AND r.cycle=s.cycle)
                AND EXISTS(SELECT 1 FROM rules r JOIN destinations d ON d.id=r.destination_id WHERE d.user_id=s.user_id AND r.active=1)
                ORDER BY s.cycle,s.rowid LIMIT ?''',(limit,)).fetchall()
            resumes=c.execute('''SELECT r.id,r.user_id FROM runs r JOIN users u ON u.id=r.user_id
                WHERE r.status='pending' AND u.eligible=1
                AND EXISTS(SELECT 1 FROM allocations a WHERE a.run_id=r.id AND a.status='waiting')
                AND NOT EXISTS(SELECT 1 FROM allocations a WHERE a.run_id=r.id AND a.status IN ('pending','unknown'))
                ORDER BY r.rowid LIMIT ?''',(limit,)).fetchall()
        runs=[]
        for r in receipts:
            try: runs.append(self.store.start_run(r['user_id'],r['id'],'automatic'))
            except DomainError as exc:
                if str(exc) not in ('CYCLE_ALREADY_CLAIMED','NO_ACTIVE_RULES','FINANCIAL_ACTION_BLOCKED'): raise
        for r in resumes:
            try: self.store.resume(r['user_id'],r['id'])
            except DomainError as exc:
                if str(exc)!='FINANCIAL_ACTION_BLOCKED': raise
        return list(dict.fromkeys(runs))

    def _review(self,c,job_id,reason,now):
        c.execute("UPDATE dispatch_queue SET state='review',reason=?,lease_token=NULL,lease_until=NULL WHERE job_id=?",(reason,job_id))
        c.execute('INSERT OR IGNORE INTO dead_letters(job_id,reason,created_at) VALUES (?,?,?)',(job_id,reason,now))

    def _unknown(self,c,job_id):
        row=self.store._one(c,'SELECT status FROM payout_jobs WHERE id=?',(job_id,))
        if row['status']=='pending': self.store._record_outcome(c,job_id,'auto-'+uuid4().hex,'unknown')

    def claim(self):
        now=self._now()
        with self.store.tx() as c:
            expired=c.execute("SELECT * FROM dispatch_queue WHERE state='leased' AND lease_until<=?",(now,)).fetchall()
            for q in expired:
                c.execute("UPDATE dispatch_attempts SET finished_at=?,result='lease_expired' WHERE token=? AND finished_at IS NULL",(now,q['lease_token']))
                self._unknown(c,q['job_id'])
                if q['attempts']>=self.max_attempts: self._review(c,q['job_id'],'ATTEMPT_BUDGET_EXHAUSTED',now)
                else: c.execute("UPDATE dispatch_queue SET state='ready',mode='verify',due_at=?,lease_token=NULL,lease_until=NULL,reason='LEASE_EXPIRED' WHERE job_id=?",(now,q['job_id']))
            while True:
                q=c.execute('''SELECT q.*,p.idempotency_key,p.status AS payout_status,a.destination_id,a.requested,u.eligible
                    FROM dispatch_queue q JOIN payout_jobs p ON p.id=q.job_id JOIN allocations a ON a.id=p.id
                    JOIN runs r ON r.id=a.run_id JOIN users u ON u.id=r.user_id
                    WHERE q.state IN ('ready','retry_wait') AND q.due_at<=? AND p.status IN ('pending','unknown')
                    ORDER BY q.due_at,q.rowid LIMIT 1''',(now,)).fetchone()
                if q is None: return None
                if q['attempts']>=self.max_attempts:
                    self._review(c,q['job_id'],'ATTEMPT_BUDGET_EXHAUSTED',now); continue
                mode='verify' if q['payout_status']=='unknown' else q['mode']
                if mode=='dispatch' and not q['eligible']:
                    self._review(c,q['job_id'],'ELIGIBILITY_REVOKED',now); continue
                token=uuid4().hex; number=q['attempts']+1
                c.execute("UPDATE dispatch_queue SET state='leased',mode=?,attempts=?,lease_token=?,lease_until=? WHERE job_id=?",(mode,number,token,now+self.lease_seconds,q['job_id']))
                c.execute('INSERT INTO dispatch_attempts(job_id,number,mode,token,started_at) VALUES (?,?,?,?,?)',(q['job_id'],number,mode,token,now))
                return Job(q['job_id'],q['idempotency_key'],q['destination_id'],q['requested'],mode,number,token)

    def finish(self,job: Job,outcome: Outcome):
        now=self._now()
        with self.store.tx() as c:
            q=self.store._one(c,'SELECT * FROM dispatch_queue WHERE job_id=?',(job.id,))
            if q['state']!='leased' or q['lease_token']!=job.token or q['lease_until']<=now: return False
            status=outcome.status
            if status not in ('settled','failed','unknown','not_sent') or (status=='settled' and not outcome.reference) or (status=='not_sent' and q['mode']!='dispatch'):
                status='unknown'
            if status=='settled':
                try: self.store._identifier(outcome.reference)
                except DomainError: status='unknown'
            c.execute('UPDATE dispatch_attempts SET finished_at=?,result=? WHERE token=?',(now,status,job.token))
            if status in ('settled','failed'):
                self.store._record_outcome(c,job.id,'auto-'+uuid4().hex,status,outcome.reference if status=='settled' else None)
                return True
            if status=='unknown': self._unknown(c,job.id)
            mode='dispatch' if status=='not_sent' else 'verify'
            if q['attempts']>=self.max_attempts:
                self._review(c,job.id,'ATTEMPT_BUDGET_EXHAUSTED',now)
            else:
                delay=min(60,2**q['attempts'])
                c.execute("UPDATE dispatch_queue SET state='retry_wait',mode=?,due_at=?,lease_token=NULL,lease_until=NULL,reason=? WHERE job_id=?",(mode,now+delay,status.upper(),job.id))
            return True

    def work_once(self,provider):
        job=self.claim()
        if job is None: return False
        # Network/fixture work happens outside the financial DB transaction.
        try:
            # Re-check eligibility/lease immediately before dispatch; no atomic guarantee across external network.
            with self.store.connect() as c:
                q=c.execute('''SELECT q.*,u.eligible,p.status AS payout_status FROM dispatch_queue q JOIN payout_jobs p ON p.id=q.job_id JOIN allocations a ON a.id=q.job_id
                  JOIN runs r ON r.id=a.run_id JOIN users u ON u.id=r.user_id WHERE q.job_id=?''',(job.id,)).fetchone()
            if q['state']!='leased' or q['lease_token']!=job.token or q['lease_until']<=self._now(): return True
            if job.mode=='dispatch' and q['payout_status']=='unknown':
                self.finish(job,Outcome('unknown')); return True
            if job.mode=='dispatch' and not q['eligible']:
                self.finish(job,Outcome('not_sent')); return True
            outcome=provider.dispatch(job) if job.mode=='dispatch' else provider.verify(job)
            if not isinstance(outcome,Outcome): outcome=Outcome('unknown')
        except Exception:
            # Never leak provider bodies, keys or PII into attempt history.
            outcome=Outcome('unknown')
        self.finish(job,outcome)
        return True

    def review_resolution(self,job_id,event_id,outcome,reference=None):
        """Trusted LOCAL fixture operator only, not exposed over HTTP. No automatic replay."""
        if outcome not in ('settled','failed'): raise DomainError('DEFINITIVE_OUTCOME_REQUIRED')
        with self.store.tx() as c:
            q=self.store._one(c,'SELECT state FROM dispatch_queue WHERE job_id=?',(job_id,))
            if q['state']!='review': raise DomainError('NOT_IN_REVIEW')
            self.store._record_outcome(c,job_id,event_id,outcome,reference)
            c.execute('UPDATE dead_letters SET resolved_at=? WHERE job_id=?',(self._now(),job_id))

    def verify(self):
        issues=self.store.verify()
        with self.store.connect() as c:
            for r in c.execute('''SELECT p.id FROM payout_jobs p LEFT JOIN dispatch_queue q ON q.job_id=p.id
              WHERE q.job_id IS NULL OR (p.status IN ('settled','failed'))<>(q.state='done')'''):
                issues.append('queue_mismatch:'+r['id'])
            for r in c.execute("SELECT q.job_id FROM dispatch_queue q LEFT JOIN dead_letters d ON d.job_id=q.job_id WHERE q.state='review' AND (d.job_id IS NULL OR d.resolved_at IS NOT NULL)"):
                issues.append('review_mismatch:'+r['job_id'])
        return issues
