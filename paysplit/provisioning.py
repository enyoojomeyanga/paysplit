"""Provisioning from independently retrieved KYC evidence; never store raw ID.
Only call with reviewed sandbox clients and organization/product configuration.
"""
import re
from uuid import uuid4
from .domain import DomainError
from .dojah import evaluate, government_identity
from .hepaid_evidence import account_matches,AccountExpectation
from .hepaid_http import HePaidError
from .administration import audit
from .direct_kyc import PREFIX, TEST_IDS

class Provisioning:
    def __init__(self,onboarding,ledger,hepaid,*,product_id,organization_id):
        if onboarding.store is not ledger.store: raise ValueError('Store mismatch')
        for value in (product_id,organization_id): ledger.store._identifier(value)
        self.kyc,self.ledger,self.store,self.hepaid=onboarding,ledger,ledger.store,hepaid
        self.product_id,self.organization_id=product_id,organization_id

    def provision(self,user):
        with self.store.connect() as c:
            identity=self.kyc._identity(c,user)
            self.store._eligible(c,user)
            profile=self.store._one(c,"SELECT * FROM kyc_profiles WHERE user_id=? AND status='approved'",(user,))
            old=c.execute('SELECT * FROM hp_wallet_binding WHERE user_id=?',(user,)).fetchone()
        ref='ps-wallet-'+user
        if old:
            if (old['product_id'],old['organization_id'])!=(self.product_id,self.organization_id):
                raise DomainError('WALLET_BINDING_CONFLICT')
            return self._details(user,old)
        if profile['reference'].startswith(PREFIX):
            raise DomainError('WALLET_BINDING_REQUIRED')
        result=self.kyc.provider.result(profile['reference'])
        if evaluate(result,profile['reference'],profile['method'])!='approved':
            self.kyc.invalidate(user)
            raise DomainError('REVERIFICATION_REQUIRED')
        method=profile['method']
        person=government_identity(result,method)
        if any(not isinstance(person.get(k),str) or person[k].strip().casefold()!=identity[k].strip().casefold() for k in ('first_name','last_name')):
            self.kyc.invalidate(user)
            raise DomainError('IDENTITY_MISMATCH')
        # A masked or absent identifier is never reconstructed or accepted from
        # the browser. Provider response shape must be confirmed in sandbox.
        number=person.get(method.lower())
        if not isinstance(number,str) or not re.fullmatch(r'[0-9]{11}',number):
            raise DomainError('VERIFIED_IDENTIFIER_UNAVAILABLE')
        data=self.hepaid.create_wallet(reference=ref,email=identity['email'],
            name=identity['first_name']+' '+identity['last_name'],external_id=user,
            method=method,number=number,idempotency_key=ref)
        provider_id=data.get('id')
        self.store._identifier(provider_id)
        expected=AccountExpectation('wallet',ref,provider_id,user,self.product_id,self.organization_id)
        account_matches(data,expected)
        account_matches(self.hepaid.wallet(ref),expected)
        # Binding rechecks current eligibility under a write transaction.
        self.ledger.bind(user,reference=ref,provider_id=provider_id,product_id=self.product_id,organization_id=self.organization_id)
        with self.store.tx() as c: audit(c,'system','wallet_provisioner','salary_account_bound',user)
        with self.store.connect() as c: bound=self.ledger._binding(c,user)
        return self._details(user,bound)

    def verify_direct(self,user,method,number):
        """Complete both Dojah checks and bind a test wallet in one fenced attempt.

        Only test identifiers are accepted. No raw ID, image, or provider body
        is saved. Approval and wallet binding commit together; a failed/unknown
        wallet request leaves the account financially restricted.
        """
        if not self.kyc.direct or method not in self.kyc.direct.methods:
            raise DomainError('DIRECT_KYC_NOT_CONFIGURED')
        if number!=TEST_IDS[method]:
            raise DomainError('SANDBOX_TEST_IDENTIFIER_REQUIRED')
        now=int(self.kyc.clock()); op=uuid4().hex; attempt=PREFIX+op
        with self.store.tx() as c:
            identity=self.kyc._identity(c,user)
            row=self.store._one(c,'SELECT * FROM kyc_profiles WHERE user_id=?',(user,))
            if row['status']=='approved': raise DomainError('ALREADY_VERIFIED')
            if row['operation'] and now-row['last_attempt']<180:
                raise DomainError('VERIFICATION_BUSY')
            if row['last_attempt'] and now-row['last_attempt']<30:
                raise DomainError('VERIFICATION_RATE_LIMIT')
            if row['reference'] and row['reference'].startswith(PREFIX) and row['method']!=method:
                raise DomainError('DIRECT_VERIFICATION_METHOD_LOCKED')
            if c.execute('SELECT 1 FROM hp_wallet_binding WHERE user_id=?',(user,)).fetchone():
                raise DomainError('BOUND_ACCOUNT_REQUIRES_REVIEW')
            self.ledger._require_no_legacy_funds(c,user)
            c.execute("""UPDATE kyc_profiles SET method=?,reference=?,ucode=NULL,status='in_progress',
                       operation=?,last_attempt=? WHERE user_id=?""",(method,attempt,op,now,user))
            c.execute('UPDATE users SET eligible=0 WHERE id=?',(user,))
            audit(c,'customer',user,'kyc_direct_started',user)
        submitted=bool(row['reference'] and row['reference'].startswith(PREFIX))
        try:
            if self.kyc.direct.verify(method,number,identity['first_name'],identity['last_name']) is not True:
                raise DomainError('DIRECT_KYC_NOT_APPROVED')
            scope=self.hepaid.product()
            if (not isinstance(scope,dict) or (scope.get('mode'),scope.get('productId'),scope.get('organizationId'))!=
                ('Test',self.product_id,self.organization_id)):
                raise HePaidError('configured_scope_mismatch')
            # Fence the result immediately before making any payment-provider
            # mutation. The final local transaction checks again.
            with self.store.tx() as c:
                self._check_attempt(c,user,identity,op,attempt)
            ref='ps-wallet-'+user
            submitted=True
            data=self.hepaid.create_wallet(reference=ref,email=identity['email'],
                name=identity['first_name']+' '+identity['last_name'],external_id=user,
                method=method,number=number,idempotency_key=ref)
            provider_id=data.get('id')
            self.store._identifier(provider_id)
            expected=AccountExpectation('wallet',ref,provider_id,user,self.product_id,self.organization_id)
            account_matches(data,expected)
            remote=account_matches(self.hepaid.wallet(ref),expected)
            details=self._accounts(remote)
            with self.store.tx() as c:
                self._check_attempt(c,user,identity,op,attempt)
                c.execute("UPDATE kyc_profiles SET status='approved',operation=NULL WHERE user_id=?",(user,))
                c.execute('UPDATE users SET eligible=1 WHERE id=?',(user,))
                self.ledger._bind(c,user,reference=ref,provider_id=provider_id,
                                  product_id=self.product_id,organization_id=self.organization_id)
                audit(c,'system','kyc_provider','kyc_approved',user)
                audit(c,'system','wallet_provisioner','salary_account_bound',user)
                c.execute('INSERT OR IGNORE INTO notifications(user_id,event,reference) VALUES (?,?,?)',
                          (user,'kyc_approved',attempt))
            return details
        except Exception:
            with self.store.tx() as c:
                # A superseded or invalidated verification cannot be revived.
                if c.execute("SELECT 1 FROM kyc_profiles WHERE user_id=? AND operation=? AND reference=?",
                             (user,op,attempt)).fetchone():
                    c.execute("UPDATE kyc_profiles SET status='action_required',operation=NULL,reference=? WHERE user_id=?",
                              (attempt if submitted else None,user))
                    c.execute('UPDATE users SET eligible=0 WHERE id=?',(user,))
                    audit(c,'system','kyc_provider','kyc_direct_action_required',user)
            raise

    def _check_attempt(self,c,user,identity,op,attempt):
        current=self.kyc._identity(c,user)
        row=self.store._one(c,'SELECT * FROM kyc_profiles WHERE user_id=?',(user,))
        if (row['operation']!=op or row['reference']!=attempt or row['status']!='in_progress'
            or any(current[k]!=identity[k] for k in ('first_name','last_name','email'))):
            raise DomainError('VERIFICATION_SUPERSEDED')
        self.ledger._require_no_legacy_funds(c,user)

    def _details(self,user,bound):
        expected=AccountExpectation('wallet',bound['reference'],bound['provider_id'],user,bound['product_id'],bound['organization_id'])
        data=account_matches(self.hepaid.wallet(bound['reference']),expected)
        return self._accounts(data)

    @staticmethod
    def _accounts(data):
        funding=data.get('fundingAccount')
        accounts=funding.get('accounts') if isinstance(funding,dict) else None
        if not isinstance(accounts,list) or not accounts: raise DomainError('FUNDING_ACCOUNT_UNAVAILABLE')
        result=[]
        for a in accounts:
            if not isinstance(a,dict) or not isinstance(a.get('accountNumber'),str) or not re.fullmatch(r'[0-9]{10}',a['accountNumber']) or not all(isinstance(a.get(k),str) and a[k].strip() for k in ('bankName','accountName','bankCode')):
                raise DomainError('INVALID_FUNDING_ACCOUNT')
            result.append({k:a[k] for k in ('accountNumber','accountName','bankName','bankCode')})
        return {'status':'active','currency':'NGN','accounts':result}
