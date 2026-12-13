"""Administrator-guided provider sandbox funding, never a balance injection.

The supplied HePaid guide documents Monnify Bank Simulator, not an API that
initiates virtual-account credits. A request is instructions, not a payment.
Only an independently posted provider receipt can be linked to a request.
"""
from datetime import datetime,timezone
from .domain import DomainError
from .hepaid_contract import validate_amount_minor
from .administration import audit
from .hepaid_evidence import AccountExpectation,account_matches

DDL="""CREATE TABLE IF NOT EXISTS hp_admin_payin(
 id TEXT PRIMARY KEY, admin_id TEXT NOT NULL REFERENCES administrators(id),
 user_id TEXT NOT NULL REFERENCES hp_wallet_binding(user_id),
 amount BIGINT NOT NULL CHECK(amount>0), created_at TEXT NOT NULL,
 receipt_id TEXT UNIQUE REFERENCES hp_credit(id))"""

class AdminPayins:
    def __init__(self,ledger,client,*,clock=lambda:datetime.now(timezone.utc)):
        self.ledger,self.store,self.client,self.clock=ledger,ledger.store,client,clock

    def migrate(self):
        with self.store.tx() as c: c.execute(DDL)

    def _admin(self,c,admin):
        self.store._one(c,'SELECT id FROM administrators WHERE id=? AND active=1',(admin,))

    def _view(self,c,row):
        result=dict(row)
        result['status']='provider_credit_linked' if row['receipt_id'] else 'awaiting_provider_funding'
        if row['receipt_id']:
            receipt=self.store._one(c,'SELECT reference,gross,net,paid_at FROM hp_credit WHERE id=?',(row['receipt_id'],))
            result['confirmed_receipt']=dict(receipt)
        return result

    def prepare(self,admin,user,key,amount):
        self.store._identifier(key)
        amount=validate_amount_minor(amount)
        with self.store.connect() as c:
            self._admin(c,admin); self.store._eligible(c,user)
            b=self.ledger._binding(c,user)
            rules=self.store._active_rules(c,user)
            if not rules: raise DomainError('NO_ACTIVE_RULES')
            existing=c.execute('SELECT * FROM hp_admin_payin WHERE id=?',(key,)).fetchone()
            if existing and (existing['admin_id'],existing['user_id'],existing['amount'])!=(admin,user,amount):
                raise DomainError('PAYIN_CONFLICT')
        expected=AccountExpectation('wallet',b['reference'],b['provider_id'],user,b['product_id'],b['organization_id'])
        data=account_matches(self.client.wallet(b['reference']),expected)
        funding=data.get('fundingAccount')
        accounts=funding.get('accounts') if isinstance(funding,dict) else None
        import re
        matches=[a for a in accounts or [] if isinstance(a,dict) and a.get('bankCode')=='035'
                 and isinstance(a.get('accountNumber'),str) and re.fullmatch(r'[0-9]{10}',a['accountNumber'])
                 and isinstance(a.get('accountName'),str) and a['accountName'].strip()]
        if len(matches)!=1 or funding.get('gateway')!='monnify':
            raise DomainError('MONNIFY_TEST_ACCOUNT_UNAVAILABLE')
        with self.store.tx() as c:
            self._admin(c,admin);self.store._eligible(c,user)
            self.ledger._binding(c,user)
            current=self.store._active_rules(c,user)
            if current!=rules: raise DomainError('RULES_CHANGED')
            old=c.execute('SELECT * FROM hp_admin_payin WHERE id=?',(key,)).fetchone()
            if old:
                if (old['admin_id'],old['user_id'],old['amount'])!=(admin,user,amount):
                    raise DomainError('PAYIN_CONFLICT')
            else:
                c.execute('INSERT INTO hp_admin_payin VALUES (?,?,?,?,?,NULL)',(key,admin,user,amount,self.clock().isoformat()))
                audit(c,'admin',admin,'hp_test_payin_prepared',key)
            row=self.store._one(c,'SELECT * FROM hp_admin_payin WHERE id=?',(key,))
            result=self._view(c,row)
        result['funding_account']={k:matches[0][k] for k in ('bankCode','accountNumber','accountName')}
        result['instructions']='Use Monnify Bank Simulator only, not a banking app. Fund the Wema test number, then wait for verified provider credit.'
        result['rules']=[{'destination_id':r.destination,'priority':r.priority,'requested_minor':r.requested(amount)} for r in rules]
        return result

    def link_receipt(self,admin,key,provider_reference):
        self.store._identifier(provider_reference)
        with self.store.tx() as c:
            self._admin(c,admin)
            row=self.store._one(c,'SELECT * FROM hp_admin_payin WHERE id=? AND admin_id=?',(key,admin))
            receipt=self.store._one(c,'SELECT * FROM hp_credit WHERE user_id=? AND reference=?',(row['user_id'],provider_reference))
            if receipt['gross']!=row['amount'] or datetime.fromisoformat(receipt['paid_at'])<datetime.fromisoformat(row['created_at']):
                raise DomainError('PAYIN_EVIDENCE_MISMATCH')
            if row['receipt_id'] and row['receipt_id']!=receipt['id']: raise DomainError('PAYIN_CONFLICT')
            linked=c.execute('SELECT id FROM hp_admin_payin WHERE receipt_id=? AND id<>?',(receipt['id'],key)).fetchone()
            if linked: raise DomainError('PAYIN_RECEIPT_ALREADY_LINKED')
            if not row['receipt_id']:
                c.execute('UPDATE hp_admin_payin SET receipt_id=? WHERE id=?',(receipt['id'],key))
                audit(c,'admin',admin,'hp_test_payin_receipt_linked',key)
            return self._view(c,self.store._one(c,'SELECT * FROM hp_admin_payin WHERE id=?',(key,)))

    def list(self,admin,limit=50,offset=0):
        with self.store.tx() as c:
            self._admin(c,admin)
            audit(c,'admin',admin,'hp_test_payins_viewed','platform')
            return [self._view(c,r) for r in c.execute('SELECT * FROM hp_admin_payin WHERE admin_id=? ORDER BY created_at DESC,id LIMIT ? OFFSET ?',(admin,limit,offset))]
