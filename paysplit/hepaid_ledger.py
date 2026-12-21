"""Opt-in segregated-wallet accounting; no provider dispatch or public routes.

Uses existing sealed double-entry journals and rule ordering. Dedicated provider
receipts/runs prevent the legacy fixture scheduler from processing them.
"""
from uuid import uuid4
from datetime import datetime,timezone,timedelta
from .domain import DomainError,minor
from .hepaid_evidence import AccountExpectation,TransferExpectation,review_inbox

SCHEMA=(
"""CREATE TABLE IF NOT EXISTS hp_wallet_binding(
 user_id TEXT PRIMARY KEY REFERENCES users(id), reference TEXT NOT NULL UNIQUE,
 provider_id TEXT NOT NULL UNIQUE, product_id TEXT NOT NULL, organization_id TEXT NOT NULL)""",
"""CREATE TABLE IF NOT EXISTS hp_credit(
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES hp_wallet_binding(user_id),
 reference TEXT NOT NULL UNIQUE, provider_id TEXT NOT NULL UNIQUE,
 cycle TEXT NOT NULL, gross BIGINT NOT NULL CHECK(gross>0),
 fee BIGINT NOT NULL CHECK(fee>=0), net BIGINT NOT NULL CHECK(net>=0 AND net<=gross),
 organization_fee BIGINT NOT NULL CHECK(organization_fee>=0), paid_at TEXT NOT NULL,
 CHECK(gross+organization_fee=net+fee))""",
"""CREATE TABLE IF NOT EXISTS hp_run(
 id TEXT PRIMARY KEY, receipt_id TEXT NOT NULL UNIQUE REFERENCES hp_credit(id),
 user_id TEXT NOT NULL REFERENCES hp_wallet_binding(user_id), cycle TEXT NOT NULL,
 UNIQUE(user_id,cycle))""",
"""CREATE TABLE IF NOT EXISTS hp_allocation(
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES hp_run(id), position BIGINT NOT NULL,
 destination_id TEXT NOT NULL REFERENCES destinations(id), kind TEXT NOT NULL,
 requested BIGINT NOT NULL CHECK(requested>=0), fee_cap BIGINT,
 available_before BIGINT, status TEXT NOT NULL CHECK(status IN
 ('waiting','skipped_zero','skipped_insufficient','skipped_fee_unapproved','reserved','successful','failed','reversed')),
 UNIQUE(run_id,position))""",
"""CREATE TABLE IF NOT EXISTS hp_allocation_snapshot(
 allocation_id TEXT PRIMARY KEY REFERENCES hp_allocation(id),
 rule_id TEXT NOT NULL, method TEXT NOT NULL, value BIGINT NOT NULL,
 priority BIGINT NOT NULL, recorded_at TEXT NOT NULL)""",
"""CREATE TABLE IF NOT EXISTS hp_intent(
 allocation_id TEXT PRIMARY KEY REFERENCES hp_allocation(id),
 reference TEXT NOT NULL UNIQUE, bank_code TEXT NOT NULL, account_number TEXT NOT NULL,
 account_name TEXT NOT NULL, provider_id TEXT UNIQUE, actual_fee BIGINT,
 CHECK(actual_fee IS NULL OR actual_fee>=0))""",
"""CREATE TABLE IF NOT EXISTS hp_applied_event(
 event_id TEXT PRIMARY KEY REFERENCES hepaid_inbox(event_id), effect TEXT NOT NULL)""",
)

def run_status(statuses):
    if any(s in ('reserved','waiting') for s in statuses): return 'pending'
    if statuses and all(s=='successful' for s in statuses): return 'successful'
    return 'partially_completed' if 'successful' in statuses else 'failed'

class WalletLedger:
    def __init__(self,store,*,reconciliation=False):
        self.store=store
        self.reconciliation=reconciliation

    def migrate(self):
        with self.store.tx() as c:
            from .hepaid_webhooks import SCHEMA as INBOX_SCHEMA
            c.execute(INBOX_SCHEMA)
            for ddl in SCHEMA: c.execute(ddl)
            # Block the legacy receipt and collection paths for bound customers.
            if hasattr(self.store,'schema'):
                c.execute("""CREATE OR REPLACE FUNCTION hp_reject_legacy() RETURNS trigger LANGUAGE plpgsql AS $hp$
                BEGIN IF EXISTS(SELECT 1 FROM hp_wallet_binding WHERE user_id=NEW.user_id) THEN
                  RAISE EXCEPTION 'legacy path prohibited' USING ERRCODE='23514'; END IF; RETURN NEW; END; $hp$""")
                for table in ('salary_receipts','collection_bindings'):
                    c.execute('DROP TRIGGER IF EXISTS hp_no_legacy ON '+table)
                    c.execute('CREATE TRIGGER hp_no_legacy BEFORE INSERT ON '+table+' FOR EACH ROW EXECUTE FUNCTION hp_reject_legacy()')
            else:
                for table in ('salary_receipts','collection_bindings'):
                    c.execute('CREATE TRIGGER IF NOT EXISTS hp_no_legacy_'+table+' BEFORE INSERT ON '+table+" WHEN EXISTS(SELECT 1 FROM hp_wallet_binding WHERE user_id=NEW.user_id) BEGIN SELECT RAISE(ABORT,'legacy path prohibited'); END")

    def bind(self,user,*,reference,provider_id,product_id,organization_id):
        """Trusted provisioning service only, after independent account ownership checks."""
        with self.store.tx() as c:
            self._bind(c,user,reference=reference,provider_id=provider_id,
                       product_id=product_id,organization_id=organization_id)

    def _bind(self,c,user,*,reference,provider_id,product_id,organization_id):
        """Bind within the caller's write transaction (including KYC approval)."""
        for v in (user,reference,provider_id,product_id,organization_id):
            self.store._identifier(v)
        self.store._eligible(c,user)
        existing=c.execute('SELECT * FROM hp_wallet_binding WHERE user_id=?',(user,)).fetchone()
        values=(user,reference,provider_id,product_id,organization_id)
        if existing:
            if tuple(existing[k] for k in ('user_id','reference','provider_id','product_id','organization_id'))!=values:
                raise DomainError('WALLET_BINDING_CONFLICT')
            return
        self._require_no_legacy_funds(c,user)
        c.execute('INSERT INTO hp_wallet_binding VALUES (?,?,?,?,?)',values)

    def _require_no_legacy_funds(self,c,user):
        if (c.execute('SELECT 1 FROM salary_receipts WHERE user_id=?',(user,)).fetchone()
            or c.execute('SELECT 1 FROM collection_bindings WHERE user_id=?',(user,)).fetchone()
            or any(self.store._balance(c,r['id']) for r in c.execute('SELECT id FROM accounts WHERE user_id=?',(user,)))):
            raise DomainError('LEGACY_FUNDS_NOT_ALLOWED')

    def _binding(self,c,user):
        return self.store._one(c,'SELECT * FROM hp_wallet_binding WHERE user_id=?',(user,))

    def credit(self,client,event_id,user):
        with self.store.connect() as c:
            b=self._binding(c,user)
        expected=AccountExpectation('wallet',b['reference'],b['provider_id'],user,b['product_id'],b['organization_id'])
        evidence=review_inbox(self.store,client,event_id,expected)
        with self.store.tx() as c:
            receipt=self._apply_credit(c,user,expected,evidence)
            self._event(c,event_id,'credit:'+receipt)
            return receipt

    def _apply_credit(self,c,user,expected,evidence):
        b=self._binding(c,user)
        if (b['reference'],b['provider_id'],b['product_id'],b['organization_id'])!=(
                expected.reference,expected.provider_id,expected.product_id,expected.organization_id) or evidence.account_reference!=b['reference']:
            raise DomainError('WALLET_BINDING_CONFLICT')
        paid=datetime.fromisoformat(evidence.paid_at)
        if paid.timestamp()>datetime.now(timezone.utc).timestamp()+300:
            raise DomainError('FUTURE_CONFIRMATION')
        cycle=paid.astimezone(timezone(timedelta(hours=1))).strftime('%Y-%m')
        old=c.execute('SELECT * FROM hp_credit WHERE reference=? OR provider_id=?',(evidence.reference,evidence.provider_id)).fetchall()
        values=(user,evidence.reference,evidence.provider_id,cycle,evidence.gross_minor,evidence.fee_minor,
                evidence.available_credit_minor,evidence.organization_fee_minor,evidence.paid_at)
        if old:
            if len(old)!=1 or tuple(old[0][k] for k in ('user_id','reference','provider_id','cycle','gross','fee','net','organization_fee'))!=values[:-1] or datetime.fromisoformat(old[0]['paid_at'])!=paid:
                raise DomainError('CREDIT_CONFLICT')
            receipt=old[0]['id']
        else:
            receipt='hp-'+uuid4().hex
            c.execute('INSERT INTO hp_credit VALUES (?,?,?,?,?,?,?,?,?,?)',(receipt,*values))
            if evidence.available_credit_minor:
                self.store._post(c,'hp-credit:'+receipt,'clearing','salary:'+user,evidence.available_credit_minor)
        c.execute('INSERT OR IGNORE INTO notifications(user_id,event,reference) VALUES (?,?,?)',(user,'salary_received',receipt))
        return receipt

    def reconciliation_ready(self,c,user):
        if not self.reconciliation:
            return True
        row=c.execute('SELECT state,last_success FROM hp_poll_checkpoint WHERE user_id=?',(user,)).fetchone()
        # A database-backed freshness gate applies to both manual and automatic
        # new executions. An incomplete scan or unknown balance is not available.
        return bool(row and row['state']=='ready' and row['last_success'] is not None
                    and 0<=datetime.now(timezone.utc).timestamp()-row['last_success']<=900)

    def require_reconciliation(self,c,user):
        if not self.reconciliation_ready(c,user):
            raise DomainError('RECONCILIATION_REQUIRED')

    def _event(self,c,event_id,effect):
        old=c.execute('SELECT effect FROM hp_applied_event WHERE event_id=?',(event_id,)).fetchone()
        if old:
            if old['effect']!=effect: raise DomainError('EVENT_CONFLICT')
        else: c.execute('INSERT INTO hp_applied_event VALUES (?,?)',(event_id,effect))

    def _preview(self,c,user,receipt,rules,fee_caps):
        import hashlib,json
        from dataclasses import asdict
        remaining=min(receipt['net'],self.store._balance(c,'salary:'+user))
        available=remaining
        rows=[]
        for r in rules:
            amount=r.requested(receipt['gross']); cap=fee_caps.get(r.destination) if r.kind=='beneficiary' else 0
            status='skipped_zero' if amount==0 else 'skipped_fee_unapproved' if cap is None else 'skipped_insufficient' if amount+cap>remaining else 'planned'
            rows.append({'destination_id':r.destination,'kind':r.kind,'requested_minor':amount,'fee_cap_minor':cap,'available_before_minor':remaining,'status':status})
            if status=='planned': remaining-=amount+cap
        revision=hashlib.sha256(json.dumps({'user':user,'receipt':receipt['id'],'available':available,'rules':[asdict(r) for r in rules],'caps':fee_caps},sort_keys=True,separators=(',',':')).encode()).hexdigest()
        return {'receipt_id':receipt['id'],'gross_minor':receipt['gross'],'net_minor':receipt['net'],'available_minor':available,'remaining_minor':remaining,'rows':rows,'revision':revision}

    def preview(self,user,receipt_id,fee_caps):
        self._validate_caps(fee_caps)
        with self.store.connect() as c:
            c.execute('BEGIN')
            self.store._eligible(c,user)
            self.require_reconciliation(c,user)
            receipt=self.store._one(c,'SELECT * FROM hp_credit WHERE id=? AND user_id=?',(receipt_id,user))
            if c.execute('SELECT 1 FROM hp_run WHERE user_id=? AND cycle=?',(user,receipt['cycle'])).fetchone(): raise DomainError('CYCLE_ALREADY_CLAIMED')
            rules=self.store._active_rules(c,user)
            if not rules: raise DomainError('NO_ACTIVE_RULES')
            return self._preview(c,user,receipt,rules,fee_caps)

    def _validate_caps(self,fee_caps):
        if not isinstance(fee_caps,dict) or len(fee_caps)>100: raise DomainError('INVALID_FEE_CAPS')
        for dest,cap in fee_caps.items():
            self.store._identifier(dest); minor(cap,zero=True)

    def start(self,user,receipt_id,fee_caps,*,expected_revision=None):
        """Trusted fee authorization snapshot, in kobo, by beneficiary destination.
        Missing fee authorization skips that rule. No external call occurs here.
        """
        self._validate_caps(fee_caps)
        with self.store.tx() as c:
            return self._start(c,user,receipt_id,fee_caps,expected_revision=expected_revision)

    def _start(self,c,user,receipt_id,fee_caps,*,expected_revision=None):
        self.store._eligible(c,user)
        self._binding(c,user)
        receipt=self.store._one(c,'SELECT * FROM hp_credit WHERE id=? AND user_id=?',(receipt_id,user))
        old=c.execute('SELECT * FROM hp_run WHERE user_id=? AND cycle=?',(user,receipt['cycle'])).fetchone()
        if old:
            if old['receipt_id']!=receipt_id: raise DomainError('CYCLE_ALREADY_CLAIMED')
            return old['id']
        self.require_reconciliation(c,user)
        rules=self.store._active_rules(c,user)
        if not rules: raise DomainError('NO_ACTIVE_RULES')
        if expected_revision is not None and self._preview(c,user,receipt,rules,fee_caps)['revision']!=expected_revision:
            raise DomainError('PREVIEW_STALE')
        run=uuid4().hex
        c.execute('INSERT INTO hp_run VALUES (?,?,?,?)',(run,receipt_id,user,receipt['cycle']))
        for pos,r in enumerate(rules):
            cap=fee_caps.get(r.destination) if r.kind=='beneficiary' else 0
            aid=uuid4().hex
            c.execute('INSERT INTO hp_allocation VALUES (?,?,?,?,?,?,?,NULL,?)',
                      (aid,run,pos,r.destination,r.kind,r.requested(receipt['gross']),cap,'waiting'))
            c.execute('INSERT INTO hp_allocation_snapshot VALUES (?,?,?,?,?,?)',
                      (aid,r.id,r.method,r.value,r.priority,datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')))
        self._advance(c,run)
        return run

    def _advance(self,c,run):
        r=self.store._one(c,'SELECT r.*,s.net FROM hp_run r JOIN hp_credit s ON s.id=r.receipt_id WHERE r.id=?',(run,))
        user=r['user_id']
        rows=c.execute('SELECT a.*,i.actual_fee FROM hp_allocation a LEFT JOIN hp_intent i ON i.allocation_id=a.id WHERE a.run_id=? ORDER BY a.position',(run,)).fetchall()
        if any(a['status']=='reserved' for a in rows): return
        if not any(a['status']=='waiting' for a in rows):
            self._notify_run_result(c,user,run)
            return
        if not self.store._one(c,'SELECT eligible FROM users WHERE id=?',(user,))['eligible']: return
        if not self.reconciliation_ready(c,user): return
        # Reversed principal is restored to salary, not automatically reallocated.
        used=sum(a['requested']+(a['actual_fee'] or 0) for a in rows if a['status'] in ('successful','reversed'))
        remaining=r['net']-used
        for a in rows:
            if a['status']!='waiting': continue
            aid,amount,cap=a['id'],a['requested'],a['fee_cap']
            available=max(0,min(remaining,self.store._balance(c,'salary:'+user)))
            if amount==0: status='skipped_zero'
            elif cap is None: status='skipped_fee_unapproved'
            elif amount+cap>available: status='skipped_insufficient'
            elif a['kind']=='wallet':
                self.store._post(c,'hp-goal:'+aid,'salary:'+user,'wallet:'+a['destination_id'],amount)
                remaining-=amount
                status='successful'
            else:
                self.store._post(c,'hp-reserve:'+aid,'salary:'+user,'reserved:'+user,amount+cap)
                status='reserved'
            c.execute('UPDATE hp_allocation SET status=?,available_before=? WHERE id=?',(status,available,aid))
            if status=='reserved': break
        self._notify_run_result(c,user,run)

    @staticmethod
    def _notify_run_result(c,user,run):
        final=[x['status'] for x in c.execute('SELECT status FROM hp_allocation WHERE run_id=?',(run,))]
        if not final: return
        result=run_status(final)
        if result=='pending': return
        events=[{'successful':'split_successful','partially_completed':'split_partial','failed':'split_failed'}[result]]
        if 'skipped_insufficient' in final: events.append('split_insufficient_funds')
        for event in events:
            c.execute('INSERT OR IGNORE INTO notifications(user_id,event,reference) VALUES (?,?,?)',(user,event,run))

    def bind_intent(self,user,allocation_id,recipient):
        """Persist resolved recipient before dispatch. No provider request."""
        from .hepaid_http import HePaidHTTP
        bank=recipient['bankCode']; number=recipient['accountNumber']; name=recipient['accountName']
        HePaidHTTP._bank_fields(bank,number)
        if not isinstance(name,str) or not 1<=len(name.strip())<=200: raise DomainError('INVALID_RECIPIENT')
        ref='hp-payout-'+allocation_id
        with self.store.tx() as c:
            self.store._eligible(c,user)
            a=self.store._one(c,'SELECT a.status FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id WHERE a.id=? AND r.user_id=?',(allocation_id,user))
            if a['status']!='reserved': raise DomainError('PAYOUT_NOT_RESERVED')
            old=c.execute('SELECT * FROM hp_intent WHERE allocation_id=?',(allocation_id,)).fetchone()
            if old:
                if (old['bank_code'],old['account_number'],old['account_name'])!=(bank,number,name):
                    raise DomainError('INTENT_CONFLICT')
            else: c.execute('INSERT INTO hp_intent VALUES (?,?,?,?,?,NULL,NULL)',(allocation_id,ref,bank,number,name))
            return ref

    def outcome(self,client,event_id,user,allocation_id):
        query='''SELECT a.*,i.reference,i.bank_code,i.account_number,i.account_name,i.provider_id,i.actual_fee,r.user_id
            FROM hp_allocation a JOIN hp_intent i ON i.allocation_id=a.id JOIN hp_run r ON r.id=a.run_id
            WHERE a.id=? AND r.user_id=?'''
        with self.store.connect() as c:
            b=self._binding(c,user)
            a=self.store._one(c,query,(allocation_id,user))
        expected=TransferExpectation(a['reference'],a['requested'],a['bank_code'],a['account_number'],
                                    a['account_name'],b['reference'],b['product_id'],b['organization_id'])
        e=review_inbox(self.store,client,event_id,expected)
        with self.store.tx() as c:
            status=self._apply_outcome(c,user,allocation_id,expected,e)
            self._event(c,event_id,'transfer:'+allocation_id)
            return status

    def _apply_outcome(self,c,user,allocation_id,expected,e):
        b=self._binding(c,user)
        query='''SELECT a.*,i.reference,i.bank_code,i.account_number,i.account_name,i.provider_id,i.actual_fee,r.user_id
            FROM hp_allocation a JOIN hp_intent i ON i.allocation_id=a.id JOIN hp_run r ON r.id=a.run_id
            WHERE a.id=? AND r.user_id=?'''
        a=self.store._one(c,query,(allocation_id,user))
        current=TransferExpectation(a['reference'],a['requested'],a['bank_code'],a['account_number'],
                                    a['account_name'],b['reference'],b['product_id'],b['organization_id'])
        if current!=expected or e.reference!=expected.reference:
            raise DomainError('TRANSFER_EVIDENCE_CONFLICT')
        if e.fee_minor>a['fee_cap']: raise DomainError('FEE_EXCEEDS_AUTHORIZATION')
        if a['provider_id'] is not None and (a['provider_id'],a['actual_fee'])!=(e.provider_id,e.fee_minor):
            raise DomainError('TRANSFER_EVIDENCE_CONFLICT')
        old=a['status']; principal=a['requested']; cap=a['fee_cap']; fee=e.fee_minor
        status={'Succeeded':'successful','Failed':'failed','Reversed':'reversed'}.get(e.status)
        if status is None: raise DomainError('OUTCOME_UNRESOLVED')
        salary='salary:'+user; reserved='reserved:'+user
        if old=='reserved':
            debit=principal+fee if status=='successful' else fee if status=='reversed' else 0
            if debit: self.store._post(c,'hp-settle:'+allocation_id,reserved,'clearing',debit)
            release=principal+cap-debit
            if release: self.store._post(c,'hp-release:'+allocation_id,reserved,salary,release)
            c.execute('UPDATE hp_intent SET provider_id=?,actual_fee=? WHERE allocation_id=?',(e.provider_id,fee,allocation_id))
        elif old=='successful' and status=='reversed':
            self.store._post(c,'hp-reverse:'+allocation_id,'clearing',salary,principal)
        elif old!=status:
            raise DomainError('TERMINAL_OUTCOME_CONFLICT')
        c.execute('UPDATE hp_allocation SET status=? WHERE id=?',(status,allocation_id))
        c.execute('INSERT OR IGNORE INTO notifications(user_id,event,reference) VALUES (?,?,?)',(user,'hp_payout_'+status,allocation_id))
        self._advance(c,a['run_id'])
        return status


    def report(self,user,run):
        with self.store.connect() as c:
            c.execute('BEGIN')
            r=dict(self.store._one(c,'SELECT r.*,s.gross,s.net,s.fee,s.organization_fee FROM hp_run r JOIN hp_credit s ON s.id=r.receipt_id WHERE r.id=? AND r.user_id=?',(run,user)))
            rows=[dict(a) for a in c.execute('SELECT a.*,i.actual_fee,s.rule_id,s.method,s.value,s.priority,s.recorded_at FROM hp_allocation a LEFT JOIN hp_intent i ON i.allocation_id=a.id LEFT JOIN hp_allocation_snapshot s ON s.allocation_id=a.id WHERE run_id=? ORDER BY position',(run,))]
            r['allocations']=rows
            r['status']=run_status([a['status'] for a in rows])
            r['balances']={a['id']:self.store._balance(c,a['id']) for a in c.execute('SELECT id FROM accounts WHERE user_id=?',(user,))}
            return r

    def verify(self):
        """Check existing sealed journals plus segregated provider reservations."""
        issues=self.store.verify()
        with self.store.connect() as c:
            for r in c.execute('SELECT user_id FROM hp_wallet_binding'):
                user=r['user_id']
                expected=c.execute("SELECT COALESCE(SUM(a.requested+a.fee_cap),0) FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id WHERE r.user_id=? AND a.status='reserved'",(user,)).fetchone()[0]
                actual=self.store._balance(c,'reserved:'+user)
                if expected==actual:
                    issues=[i for i in issues if i!='reservation_mismatch:'+user]
                else: issues.append('hp_reservation_mismatch:'+user)
                total=c.execute('SELECT COALESCE(SUM(net),0) FROM hp_credit WHERE user_id=?',(user,)).fetchone()[0]
                spent=c.execute("""SELECT COALESCE(SUM(CASE WHEN a.status='successful' THEN a.requested+i.actual_fee WHEN a.status='reversed' THEN i.actual_fee ELSE 0 END),0) FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id JOIN hp_intent i ON i.allocation_id=a.id WHERE r.user_id=?""",(user,)).fetchone()[0]
                balances=sum(self.store._balance(c,a['id']) for a in c.execute('SELECT id FROM accounts WHERE user_id=?',(user,)))
                if balances!=total-spent: issues.append('hp_funds_mismatch:'+user)
        return issues
