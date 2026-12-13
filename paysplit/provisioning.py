"""Provisioning from independently retrieved KYC evidence; never store raw ID.
Only call with reviewed sandbox clients and organization/product configuration.
"""
import re
from .domain import DomainError
from .dojah import evaluate
from .hepaid_evidence import account_matches,AccountExpectation
from .administration import audit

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
        result=self.kyc.provider.result(profile['reference'])
        if evaluate(result,profile['reference'],profile['method'])!='approved':
            self.kyc.invalidate(user)
            raise DomainError('REVERIFICATION_REQUIRED')
        method=profile['method']
        person=result['data']['government_data']['data'][method.lower()]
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

    def _details(self,user,bound):
        expected=AccountExpectation('wallet',bound['reference'],bound['provider_id'],user,bound['product_id'],bound['organization_id'])
        data=account_matches(self.hepaid.wallet(bound['reference']),expected)
        funding=data.get('fundingAccount')
        accounts=funding.get('accounts') if isinstance(funding,dict) else None
        if not isinstance(accounts,list) or not accounts: raise DomainError('FUNDING_ACCOUNT_UNAVAILABLE')
        result=[]
        for a in accounts:
            if not isinstance(a,dict) or not isinstance(a.get('accountNumber'),str) or not re.fullmatch(r'[0-9]{10}',a['accountNumber']) or not all(isinstance(a.get(k),str) and a[k].strip() for k in ('bankName','accountName','bankCode')):
                raise DomainError('INVALID_FUNDING_ACCOUNT')
            result.append({k:a[k] for k in ('accountNumber','accountName','bankName','bankCode')})
        return {'status':'active','currency':'NGN','accounts':result}
