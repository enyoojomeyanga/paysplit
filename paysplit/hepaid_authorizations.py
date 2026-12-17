"""Beneficiary consent and automatic execution. All money stays in sandbox.
The customer must approve exact provider-resolved bank details. A new bank
account requires a new destination; no silent mutation of approved recipients.
"""
import json
from dataclasses import asdict
from datetime import datetime,timezone
from .domain import DomainError,minor
from .hepaid_http import HePaidHTTP
from .administration import audit

SCHEMA=(
"""CREATE TABLE IF NOT EXISTS hp_recipient(
 destination_id TEXT PRIMARY KEY REFERENCES destinations(id),
 user_id TEXT NOT NULL REFERENCES users(id),
 bank_code TEXT NOT NULL, account_number TEXT NOT NULL, account_name TEXT NOT NULL,
 approved BIGINT NOT NULL DEFAULT 0 CHECK(approved IN (0,1)))""",
"""CREATE TABLE IF NOT EXISTS hp_auto_policy(
 user_id TEXT PRIMARY KEY REFERENCES hp_wallet_binding(user_id),
 snapshot TEXT NOT NULL, fee_caps TEXT NOT NULL, effective_at TEXT NOT NULL,
 enabled BIGINT NOT NULL CHECK(enabled IN (0,1)))""",
"""CREATE TABLE IF NOT EXISTS hp_run_consent(
 run_id TEXT PRIMARY KEY REFERENCES hp_run(id), mode TEXT NOT NULL CHECK(mode IN ('manual','automatic')),
 policy_effective_at TEXT)""",
)

class Authorizations:
    def __init__(self,ledger,*,clock=lambda:datetime.now(timezone.utc)):
        self.ledger,self.store,self.clock=ledger,ledger.store,clock

    def migrate(self):
        self.ledger.migrate()
        with self.store.tx() as c:
            for ddl in SCHEMA: c.execute(ddl)

    def resolve(self,client,user,dest,bank,number):
        """Trusted service, not a public paid name-enquiry route."""
        HePaidHTTP._bank_fields(bank,number)
        with self.store.connect() as c:
            self.store._eligible(c,user)
            self.store._one(c,"SELECT id FROM destinations WHERE id=? AND user_id=? AND kind='beneficiary'",(dest,user))
        result=client.resolve_bank_account(bank,number)
        name=result.get('accountName')
        if result.get('bankCode')!=bank or result.get('accountNumber')!=number or not isinstance(name,str) or not 1<=len(name.strip())<=200:
            raise DomainError('RECIPIENT_EVIDENCE_MISMATCH')
        with self.store.tx() as c:
            self.store._eligible(c,user)
            self.store._one(c,"SELECT id FROM destinations WHERE id=? AND user_id=? AND kind='beneficiary'",(dest,user))
            old=c.execute('SELECT * FROM hp_recipient WHERE destination_id=?',(dest,)).fetchone()
            if old:
                if (old['user_id'],old['bank_code'],old['account_number'],old['account_name'])!=(user,bank,number,name):
                    raise DomainError('RECIPIENT_CHANGE_REQUIRES_NEW_DESTINATION')
            else:
                c.execute('INSERT INTO hp_recipient VALUES (?,?,?,?,?,0)',(dest,user,bank,number,name))
            return {'bankCode':bank,'accountNumber':number,'accountName':name}

    def recipient(self,user,dest):
        with self.store.connect() as c:
            row=self.store._one(c,'SELECT * FROM hp_recipient WHERE user_id=? AND destination_id=?',(user,dest))
            return {'bankCode':row['bank_code'],'accountNumber':row['account_number'],'accountName':row['account_name'],'approved':bool(row['approved'])}

    def approve(self,user,dest,bank,number,name):
        with self.store.tx() as c:
            self.store._eligible(c,user)
            row=self.store._one(c,'SELECT * FROM hp_recipient WHERE user_id=? AND destination_id=?',(user,dest))
            if (row['bank_code'],row['account_number'],row['account_name'])!=(bank,number,name):
                raise DomainError('RECIPIENT_EVIDENCE_MISMATCH')
            c.execute('UPDATE hp_recipient SET approved=1 WHERE destination_id=?',(dest,))
            audit(c,'customer',user,'hp_recipient_approved',dest)

    def revoke(self,user,dest):
        with self.store.tx() as c:
            self.store._one(c,'SELECT destination_id FROM hp_recipient WHERE user_id=? AND destination_id=?',(user,dest))
            c.execute('UPDATE hp_recipient SET approved=0 WHERE destination_id=?',(dest,))
            c.execute('UPDATE hp_auto_policy SET enabled=0 WHERE user_id=?',(user,))
            audit(c,'customer',user,'hp_recipient_revoked',dest)

    def _snapshot(self,c,user,caps):
        rules=self.store._active_rules(c,user)
        if not rules: raise DomainError('NO_ACTIVE_RULES')
        beneficiaries={r.destination for r in rules if r.kind=='beneficiary'}
        if set(caps)!=beneficiaries:
            raise DomainError('FEE_AUTHORIZATION_REQUIRED')
        recipients=[]
        for dest in sorted(beneficiaries):
            row=self.store._one(c,'SELECT * FROM hp_recipient WHERE user_id=? AND destination_id=? AND approved=1',(user,dest))
            recipients.append([dest,row['bank_code'],row['account_number'],row['account_name']])
        return json.dumps({'rules':[asdict(r) for r in rules],'recipients':recipients},sort_keys=True,separators=(',',':'))

    def enable(self,user,caps):
        self.ledger._validate_caps(caps)
        with self.store.tx() as c:
            self.store._eligible(c,user)
            self.ledger._binding(c,user)
            snap=self._snapshot(c,user,caps)
            now=self.clock().astimezone(timezone.utc).isoformat()
            c.execute('''INSERT INTO hp_auto_policy VALUES (?,?,?,?,1)
                ON CONFLICT(user_id) DO UPDATE SET snapshot=excluded.snapshot,fee_caps=excluded.fee_caps,
                effective_at=excluded.effective_at,enabled=1''',(user,snap,json.dumps(caps,sort_keys=True),now))
            audit(c,'customer',user,'hp_automation_enabled',user)

    def disable(self,user):
        with self.store.tx() as c:
            c.execute('UPDATE hp_auto_policy SET enabled=0 WHERE user_id=?',(user,))
            audit(c,'customer',user,'hp_automation_disabled',user)

    def manual_start(self,user,receipt,caps,revision):
        self.ledger._validate_caps(caps)
        with self.store.tx() as c:
            self.store._eligible(c,user)
            rules=self.store._active_rules(c,user)
            destinations={r.destination for r in rules if r.kind=='beneficiary'}
            if not set(caps)<=destinations:
                raise DomainError('INVALID_FEE_CAPS')
            for dest in caps:
                self.store._one(c,'SELECT destination_id FROM hp_recipient WHERE user_id=? AND destination_id=? AND approved=1',(user,dest))
            old=c.execute('SELECT id FROM hp_run WHERE receipt_id=? AND user_id=?',(receipt,user)).fetchone()
            if old:
                return old['id']
            run=self.ledger._start(c,user,receipt,caps,expected_revision=revision)
            c.execute("INSERT INTO hp_run_consent VALUES (?,'manual',NULL)",(run,))
            return run

    def schedule(self,limit=20):
        """Opt-in prospective receipts only; atomic rule/consent recheck and start."""
        if type(limit) is not int or not 1<=limit<=100: raise ValueError('Invalid limit')
        with self.store.connect() as c:
            rows=c.execute("""SELECT s.id,s.user_id,s.paid_at FROM hp_credit s
                JOIN hp_auto_policy p ON p.user_id=s.user_id JOIN users u ON u.id=s.user_id
                WHERE p.enabled=1 AND u.eligible=1 AND NOT EXISTS
                (SELECT 1 FROM hp_run r WHERE r.user_id=s.user_id AND r.cycle=s.cycle)
                ORDER BY s.paid_at,s.id""").fetchall()
        runs=[]
        for row in rows:
            if len(runs)>=limit: break
            with self.store.tx() as c:
                p=c.execute('SELECT * FROM hp_auto_policy WHERE user_id=? AND enabled=1',(row['user_id'],)).fetchone()
                if not p: continue
                if datetime.fromisoformat(row['paid_at'])<datetime.fromisoformat(p['effective_at']): continue
                user=row['user_id']
                if not self.store._one(c,'SELECT eligible FROM users WHERE id=?',(user,))['eligible']: continue
                if not self.ledger.reconciliation_ready(c,user): continue
                if self.ledger.reconciliation:
                    activated=self.store._one(c,'SELECT activated_at FROM hp_poll_control WHERE id=1')[0]
                    if datetime.fromisoformat(row['paid_at']).timestamp()<activated: continue
                caps=json.loads(p['fee_caps'])
                try:
                    valid=self._snapshot(c,user,caps)==p['snapshot']
                except DomainError:
                    valid=False
                if not valid:
                    c.execute('UPDATE hp_auto_policy SET enabled=0 WHERE user_id=?',(user,))
                    audit(c,'system','scheduler','hp_policy_stale',user)
                    continue
                receipt=self.store._one(c,'SELECT * FROM hp_credit WHERE id=? AND user_id=?',(row['id'],user))
                if c.execute('SELECT 1 FROM hp_run WHERE user_id=? AND cycle=?',(user,receipt['cycle'])).fetchone(): continue
                run=self.ledger._start(c,user,row['id'],caps)
                c.execute("INSERT INTO hp_run_consent VALUES (?,'automatic',?)",(run,p['effective_at']))
                runs.append(run)
        return runs
