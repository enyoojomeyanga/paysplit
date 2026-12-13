"""Local transactional sandbox. No network, no real provider integration or auth."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import re
import hashlib
import json
from dataclasses import asdict
from uuid import uuid4
from .domain import DomainError, Rule, minor, ordered_rules, preview

class Store:
    def __init__(self, path):
        self.path = str(path)
        with self.connect() as c:
            c.executescript(Path(__file__).with_name('schema.sql').read_text())

    @contextmanager
    def connect(self):
        c = sqlite3.connect(self.path, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        try:
            yield c
        finally:
            c.close()

    @contextmanager
    def tx(self):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            try:
                yield c
                c.commit()
            except BaseException:
                c.rollback()
                raise

    @staticmethod
    def _one(c, sql, args=()):
        row = c.execute(sql,args).fetchone()
        if row is None:
            raise DomainError('NOT_FOUND')
        return row

    @staticmethod
    def _identifier(value):
        if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',value):
            raise DomainError('INVALID_IDENTIFIER')

    def fixture_user(self, user_id, eligible=False):
        """Trusted local test setup only; never an authentication endpoint."""
        self._identifier(user_id)
        if type(eligible) is not bool:
            raise DomainError('INVALID_ELIGIBILITY')
        with self.tx() as c:
            c.execute('INSERT INTO users VALUES (?,?)',(user_id,int(eligible)))
            for kind in ('salary','reserved'):
                c.execute('INSERT INTO accounts(id,user_id,kind) VALUES (?,?,?)',(f'{kind}:{user_id}',user_id,kind))

    def fixture_eligibility(self,user_id,eligible):
        if type(eligible) is not bool:
            raise DomainError('INVALID_ELIGIBILITY')
        with self.tx() as c:
            self._one(c,'SELECT id FROM users WHERE id=?',(user_id,))
            c.execute('UPDATE users SET eligible=? WHERE id=?',(int(eligible),user_id))

    def add_destination(self,user_id,destination_id,kind):
        self._identifier(destination_id)
        if kind not in ('wallet','beneficiary'):
            raise DomainError('INVALID_DESTINATION_KIND')
        with self.tx() as c:
            self._one(c,'SELECT id FROM users WHERE id=?',(user_id,))
            c.execute('INSERT INTO destinations VALUES (?,?,?)',(destination_id,user_id,kind))
            if kind=='wallet':
                c.execute('INSERT INTO accounts(id,user_id,kind) VALUES (?,?,?)',(f'wallet:{destination_id}',user_id,kind))

    def save_rule(self,user_id,rule_id,destination_id,method,value,priority,active=False):
        self._identifier(rule_id)
        with self.tx() as c:
            d=self._one(c,'SELECT * FROM destinations WHERE id=? AND user_id=?',(destination_id,user_id))
            Rule(rule_id,destination_id,d['kind'],method,value,priority,1,active)
            if active:
                self._eligible(c,user_id)
            existing=c.execute('SELECT * FROM rules WHERE destination_id=?',(destination_id,)).fetchone()
            if existing:
                if existing['id']!=rule_id:
                    raise DomainError('DESTINATION_ALREADY_HAS_RULE')
                c.execute('UPDATE rules SET method=?,value=?,priority=?,active=? WHERE id=?',(method,value,priority,int(active),rule_id))
            else:
                c.execute('INSERT INTO rules(id,destination_id,method,value,priority,active) VALUES (?,?,?,?,?,?)',(rule_id,destination_id,method,value,priority,int(active)))

    def _eligible(self,c,user_id):
        if not self._one(c,'SELECT eligible FROM users WHERE id=?',(user_id,))['eligible']:
            raise DomainError('FINANCIAL_ACTION_BLOCKED')

    @staticmethod
    def _balance(c,account_id):
        row=c.execute('SELECT kind FROM accounts WHERE id=?',(account_id,)).fetchone()
        if row is None: raise DomainError('NOT_FOUND')
        normal='D' if row['kind']=='asset' else 'C'
        return c.execute('SELECT COALESCE(SUM(CASE e.side WHEN ? THEN e.amount ELSE -e.amount END),0) FROM entries e JOIN journals j ON j.id=e.journal_id WHERE e.account_id=? AND j.sealed=1',(normal,account_id)).fetchone()[0]

    def _post(self,c,ref,debit,credit,amount):
        minor(amount)
        if debit==credit: raise DomainError('SELF_JOURNAL')
        c.execute('INSERT INTO journals(id) VALUES (?)',(ref,))
        c.executemany('INSERT INTO entries(journal_id,account_id,side,amount) VALUES (?,?,?,?)',[(ref,debit,'D',amount),(ref,credit,'C',amount)])
        c.execute('UPDATE journals SET sealed=1 WHERE id=?',(ref,))
        if any(self._balance(c,a)<0 for a in (debit,credit)):
            raise DomainError('NEGATIVE_BALANCE')

    def fixture_confirm_salary(self,user_id,receipt_id,cycle,amount):
        """Trusted local fixture only. Production must verify provider before calling equivalent."""
        self._identifier(receipt_id); minor(amount)
        if not isinstance(cycle,str) or not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])',cycle):
            raise DomainError('INVALID_CYCLE')
        with self.tx() as c:
            self._eligible(c,user_id)
            existing=c.execute('SELECT * FROM salary_receipts WHERE id=?',(receipt_id,)).fetchone()
            if existing:
                if (existing['user_id'],existing['cycle'],existing['amount'])!=(user_id,cycle,amount):
                    raise DomainError('RECEIPT_CONFLICT')
                return receipt_id
            c.execute('INSERT INTO salary_receipts VALUES (?,?,?,?)',(receipt_id,user_id,cycle,amount))
            self._post(c,'receipt:'+receipt_id,'clearing','salary:'+user_id,amount)
            return receipt_id

    def _active_rules(self,c,user_id):
        raw=c.execute('SELECT r.*,d.kind FROM rules r JOIN destinations d ON d.id=r.destination_id WHERE d.user_id=?',(user_id,)).fetchall()
        return ordered_rules([Rule(r['id'],r['destination_id'],r['kind'],r['method'],r['value'],r['priority'],r['seq'],bool(r['active'])) for r in raw])

    def _preview(self,c,user_id,receipt,rules):
        if not rules: raise DomainError('NO_ACTIVE_RULES')
        available=min(receipt['amount'],self._balance(c,'salary:'+user_id))
        result=preview(receipt['amount'],available,rules)
        snapshot={'user_id':user_id,'receipt_id':receipt['id'],'cycle':receipt['cycle'],
                  'salary_minor':receipt['amount'],'available_minor':available,
                  'rules':[asdict(r) for r in rules]}
        revision=hashlib.sha256(json.dumps(snapshot,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        return {**result,**snapshot,'revision':revision}

    def preview_run(self,user_id,receipt_id):
        with self.connect() as c:
            c.execute('BEGIN')
            self._eligible(c,user_id)
            receipt=self._one(c,'SELECT * FROM salary_receipts WHERE id=? AND user_id=?',(receipt_id,user_id))
            if c.execute('SELECT 1 FROM runs WHERE user_id=? AND cycle=?',(user_id,receipt['cycle'])).fetchone():
                raise DomainError('CYCLE_ALREADY_CLAIMED')
            return self._preview(c,user_id,receipt,self._active_rules(c,user_id))

    def start_run(self,user_id,receipt_id,trigger,*,expected_revision=None):
        if trigger not in ('automatic','manual'): raise DomainError('INVALID_TRIGGER')
        with self.tx() as c:
            self._eligible(c,user_id)
            receipt=self._one(c,'SELECT * FROM salary_receipts WHERE id=? AND user_id=?',(receipt_id,user_id))
            existing=c.execute('SELECT * FROM runs WHERE user_id=? AND cycle=?',(user_id,receipt['cycle'])).fetchone()
            if existing:
                if existing['receipt_id']!=receipt_id: raise DomainError('CYCLE_ALREADY_CLAIMED')
                return existing['id']
            rules=self._active_rules(c,user_id)
            if not rules: raise DomainError('NO_ACTIVE_RULES')
            if expected_revision is not None and self._preview(c,user_id,receipt,rules)['revision'] != expected_revision:
                raise DomainError('PREVIEW_STALE')
            run_id=str(uuid4())
            c.execute('INSERT INTO runs VALUES (?,?,?,?,?,?)',(run_id,receipt_id,user_id,receipt['cycle'],trigger,'pending'))
            for pos,r in enumerate(rules):
                c.execute('INSERT INTO allocations(id,run_id,position,rule_id,destination_id,kind,method,value,priority,requested,status) VALUES (?,?,?,?,?,?,?,?,?,?,?)',(str(uuid4()),run_id,pos,r.id,r.destination,r.kind,r.method,r.value,r.priority,r.requested(receipt['amount']),'waiting'))
            self._advance(c,run_id)
            return run_id

    def _advance(self,c,run_id):
        run=self._one(c,'SELECT r.*,s.amount AS salary FROM runs r JOIN salary_receipts s ON s.id=r.receipt_id WHERE r.id=?',(run_id,))
        user=run['user_id']; salary='salary:'+user; reserved='reserved:'+user
        rows=c.execute('SELECT * FROM allocations WHERE run_id=? ORDER BY position',(run_id,)).fetchall()
        if any(r['status'] in ('pending','unknown') for r in rows): return
        # A revoked eligibility pauses the remaining instructions; no further funds move.
        if not self._one(c,'SELECT eligible FROM users WHERE id=?',(user,))['eligible'] and any(r['status']=='waiting' for r in rows): return
        remaining=run['salary']-sum(r['requested'] for r in rows if r['status']=='successful')
        for r in rows:
            if r['status']!='waiting': continue
            a=r['requested']; available=min(remaining,self._balance(c,salary)); aid=r['id']
            if a==0: status='skipped_zero'
            elif a>available: status='skipped_insufficient'
            elif r['kind']=='wallet':
                self._post(c,'wallet:'+aid,salary,'wallet:'+r['destination_id'],a)
                remaining-=a; status='successful'
            else:
                self._post(c,'reserve:'+aid,salary,reserved,a)
                c.execute('INSERT INTO payout_jobs VALUES (?,?,?,NULL)',(aid,'payout-'+aid,'pending'))
                c.execute('UPDATE allocations SET status=?,available_before=? WHERE id=?',('pending',available,aid))
                return
            c.execute('UPDATE allocations SET status=?,available_before=? WHERE id=?',(status,available,aid))
        statuses=[r[0] for r in c.execute('SELECT status FROM allocations WHERE run_id=?',(run_id,))]
        result='successful' if all(s=='successful' for s in statuses) else 'partially_completed' if 'successful' in statuses else 'failed'
        c.execute('UPDATE runs SET status=? WHERE id=?',(result,run_id))

    def resume(self,user_id,run_id):
        with self.tx() as c:
            self._eligible(c,user_id)
            self._one(c,'SELECT id FROM runs WHERE id=? AND user_id=?',(run_id,user_id))
            self._advance(c,run_id)

    def fixture_outcome(self,job_id,event_id,outcome,provider_ref=None):
        """Trusted local outcome injection; no webhook/API is exposed."""
        self._identifier(event_id)
        if outcome not in ('unknown','settled','failed'): raise DomainError('INVALID_OUTCOME')
        if outcome=='settled' and not provider_ref: raise DomainError('PROVIDER_REFERENCE_REQUIRED')
        if provider_ref is not None: self._identifier(provider_ref)
        with self.tx() as c:
            self._record_outcome(c,job_id,event_id,outcome,provider_ref)

    def _record_outcome(self,c,job_id,event_id,outcome,provider_ref=None):
        """Internal transactional outcome application; caller must establish trust."""
        self._identifier(event_id)
        if outcome not in ('unknown','settled','failed'): raise DomainError('INVALID_OUTCOME')
        if outcome=='settled' and not provider_ref: raise DomainError('PROVIDER_REFERENCE_REQUIRED')
        if provider_ref is not None: self._identifier(provider_ref)
        j=self._one(c,'SELECT j.*,a.run_id,a.requested,r.user_id FROM payout_jobs j JOIN allocations a ON a.id=j.id JOIN runs r ON r.id=a.run_id WHERE j.id=?',(job_id,))
        e=c.execute('SELECT * FROM outcome_events WHERE id=?',(event_id,)).fetchone()
        if e:
            if (e['job_id'],e['outcome'],e['provider_ref'])!=(job_id,outcome,provider_ref): raise DomainError('EVENT_CONFLICT')
            return
        if j['status'] in ('settled','failed'):
            if j['status']!=outcome or (provider_ref is not None and j['provider_ref']!=provider_ref): raise DomainError('TERMINAL_OUTCOME_CONFLICT')
            c.execute('INSERT INTO outcome_events VALUES (?,?,?,?)',(event_id,job_id,outcome,provider_ref)); return
        if j['provider_ref'] and provider_ref and j['provider_ref']!=provider_ref: raise DomainError('PROVIDER_REFERENCE_CONFLICT')
        user=j['user_id']; amount=j['requested']
        if outcome=='settled': self._post(c,'settle:'+job_id,'reserved:'+user,'clearing',amount)
        if outcome=='failed': self._post(c,'release:'+job_id,'reserved:'+user,'salary:'+user,amount)
        c.execute('UPDATE payout_jobs SET status=?,provider_ref=COALESCE(provider_ref,?) WHERE id=?',(outcome,provider_ref,job_id))
        c.execute('INSERT INTO outcome_events VALUES (?,?,?,?)',(event_id,job_id,outcome,provider_ref))
        c.execute('UPDATE allocations SET status=? WHERE id=?',('successful' if outcome=='settled' else outcome,job_id))
        self._advance(c,j['run_id'])

    def report(self,user_id,run_id):
        with self.connect() as c:
            c.execute('BEGIN')
            run=dict(self._one(c,'SELECT * FROM runs WHERE id=? AND user_id=?',(run_id,user_id)))
            run['allocations']=[dict(r) for r in c.execute('SELECT a.*,j.idempotency_key FROM allocations a LEFT JOIN payout_jobs j ON a.id=j.id WHERE run_id=? ORDER BY position',(run_id,))]
            run['balances']={r['id']:self._balance(c,r['id']) for r in c.execute('SELECT id FROM accounts WHERE user_id=?',(user_id,))}
            return run

    def verify(self):
        """Internal invariants only; not provider reconciliation."""
        with self.connect() as c:
            c.execute('BEGIN')
            issues=[]
            for r in c.execute('SELECT j.id,j.sealed,COUNT(e.id) AS n,COALESCE(SUM(CASE e.side WHEN \'D\' THEN e.amount ELSE -e.amount END),0) AS delta FROM journals j LEFT JOIN entries e ON j.id=e.journal_id GROUP BY j.id'):
                if not r['sealed'] or r['n']<2 or r['delta']!=0: issues.append('journal:'+r['id'])
            for r in c.execute('SELECT id,kind FROM accounts'):
                b=self._balance(c,r['id'])
                if b<0: issues.append('negative:'+r['id'])
            liabilities=sum(self._balance(c,r['id']) for r in c.execute("SELECT id FROM accounts WHERE kind!='asset'"))
            if liabilities!=self._balance(c,'clearing'): issues.append('clearing_mismatch')
            for r in c.execute('SELECT r.id,s.amount,COALESCE(SUM(CASE WHEN a.status IN (\'successful\',\'pending\',\'unknown\') THEN a.requested ELSE 0 END),0) AS allocated FROM runs r JOIN salary_receipts s ON r.receipt_id=s.id LEFT JOIN allocations a ON a.run_id=r.id GROUP BY r.id,s.amount'):
                if r['allocated']>r['amount']: issues.append('overallocated:'+r['id'])
            for r in c.execute('SELECT id FROM users'):
                pending=c.execute("SELECT COALESCE(SUM(a.requested),0) FROM allocations a JOIN runs r ON r.id=a.run_id WHERE r.user_id=? AND a.status IN ('pending','unknown')",(r['id'],)).fetchone()[0]
                if pending!=self._balance(c,'reserved:'+r['id']): issues.append('reservation_mismatch:'+r['id'])
            return issues
