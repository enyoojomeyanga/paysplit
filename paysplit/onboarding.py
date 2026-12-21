"""Resumable, provider-backed Nigerian onboarding. Never persist BVN/NIN or selfies."""
import re
from time import time
from uuid import uuid4
from .domain import DomainError
from .dojah import evaluate, government_identity, KYCProviderError, token
from .administration import audit
from .direct_kyc import PREFIX

DDL="""CREATE TABLE IF NOT EXISTS kyc_profiles(
 user_id TEXT PRIMARY KEY REFERENCES users(id),
 country TEXT NOT NULL, phone TEXT NOT NULL,
 method TEXT, reference TEXT UNIQUE, ucode TEXT,
 status TEXT NOT NULL CHECK(status IN ('not_started','in_progress','pending_review','action_required','approved','rejected','reverification_required')),
 operation TEXT, last_attempt BIGINT NOT NULL DEFAULT 0)"""

class Onboarding:
    def __init__(self,store,provider,*,clock=time,direct=None):
        self.store,self.provider,self.clock=store,provider,clock
        self.direct=direct

    def migrate(self):
        with self.store.tx() as c: c.execute(DDL)

    def _identity(self,c,user):
        return self.store._one(c,"SELECT id,first_name,last_name,email FROM auth_identities WHERE id=? AND role='customer' AND active=1 AND verified_at IS NOT NULL",(user,))

    def profile(self,user,country,phone):
        if country!='NG': raise DomainError('UNSUPPORTED_COUNTRY')
        if not isinstance(phone,str): raise DomainError('INVALID_PHONE')
        phone=phone.strip()
        if re.fullmatch(r'0[789][01][0-9]{8}',phone): phone='+234'+phone[1:]
        if not re.fullmatch(r'\+234[789][01][0-9]{8}',phone): raise DomainError('INVALID_PHONE')
        with self.store.tx() as c:
            self._identity(c,user)
            old=c.execute('SELECT * FROM kyc_profiles WHERE user_id=?',(user,)).fetchone()
            if old:
                if old['phone']!=phone and (old['reference'] or old['operation']):
                    raise DomainError('PROFILE_CHANGE_REQUIRES_REVERIFICATION')
                c.execute('UPDATE kyc_profiles SET phone=? WHERE user_id=?',(phone,user))
            else:
                c.execute("INSERT INTO kyc_profiles(user_id,country,phone,status) VALUES (?,?,?,'not_started')",(user,country,phone))
                c.execute('UPDATE users SET eligible=0 WHERE id=?',(user,))
            audit(c,'customer',user,'kyc_profile_saved',user)
        return self.status(user)

    def status(self,user):
        with self.store.connect() as c:
            self._identity(c,user)
            row=c.execute('SELECT * FROM kyc_profiles WHERE user_id=?',(user,)).fetchone()
            eligible=bool(self.store._one(c,'SELECT eligible FROM users WHERE id=?',(user,))['eligible'])
            if not row: return {'status':'not_started','profile_complete':False,'eligible':False,
                                'direct_methods':list(self.direct.methods) if self.direct else []}
            result={'country':row['country'],'phone':row['phone'],'method':row['method'],
                    'status':row['status'],'profile_complete':True,'eligible':eligible and row['status']=='approved',
                    'direct_methods':list(self.direct.methods) if self.direct else [],
                    'direct_attempt':bool(row['reference'] and row['reference'].startswith(PREFIX))}
            if row['ucode'] and row['status'] in ('in_progress','pending_review','action_required'):
                result['verification_url']='https://identity.dojah.io/verify/'+token(row['ucode'])
            return result

    def start(self,user,method):
        if method not in ('BVN','NIN'): raise DomainError('INVALID_ID_METHOD')
        now=int(self.clock()); op=uuid4().hex
        with self.store.tx() as c:
            identity=self._identity(c,user)
            row=self.store._one(c,'SELECT * FROM kyc_profiles WHERE user_id=?',(user,))
            if row['reference'] and row['reference'].startswith(PREFIX):
                if row['operation'] and now-row['last_attempt']<180: raise DomainError('VERIFICATION_BUSY')
                if row['status']=='approved': raise DomainError('ALREADY_VERIFIED')
                raise DomainError('DIRECT_VERIFICATION_RETRY_REQUIRED')
            if row['reference'] and row['status'] in ('in_progress','pending_review'):
                if row['method']!=method: raise DomainError('ACTIVE_VERIFICATION_EXISTS')
                resume=True
            else:
                resume=False
                if row['status']=='approved': raise DomainError('ALREADY_VERIFIED')
                if row['operation'] and now-row['last_attempt']<120: raise DomainError('VERIFICATION_BUSY')
                if row['last_attempt'] and now-row['last_attempt']<30: raise DomainError('VERIFICATION_RATE_LIMIT')
                c.execute("UPDATE kyc_profiles SET method=?,reference=NULL,ucode=NULL,status='in_progress',operation=?,last_attempt=? WHERE user_id=?",(method,op,now,user))
                c.execute('UPDATE users SET eligible=0 WHERE id=?',(user,))
        if resume: return self.status(user)
        try:
            ref,ucode=self.provider.initiate(user,method,identity['first_name'],identity['last_name'])
            token(ref,10); token(ucode)
        except Exception:
            with self.store.tx() as c:
                c.execute("UPDATE kyc_profiles SET status='action_required',operation=NULL WHERE user_id=? AND operation=?",(user,op))
            raise KYCProviderError('PROVIDER_UNAVAILABLE') from None
        with self.store.tx() as c:
            row=self.store._one(c,'SELECT operation FROM kyc_profiles WHERE user_id=?',(user,))
            if row['operation']!=op: raise DomainError('VERIFICATION_SUPERSEDED')
            c.execute('UPDATE kyc_profiles SET reference=?,ucode=?,operation=NULL WHERE user_id=?',(ref,ucode,user))
            audit(c,'customer',user,'kyc_started',user)
        return self.status(user)

    def refresh(self,user):
        now=int(self.clock()); op=uuid4().hex
        with self.store.tx() as c:
            identity=self._identity(c,user)
            row=self.store._one(c,'SELECT * FROM kyc_profiles WHERE user_id=?',(user,))
            if not row['reference'] or row['reference'].startswith(PREFIX) or row['status']=='reverification_required': raise DomainError('NO_ACTIVE_VERIFICATION')
            if row['operation'] and now-row['last_attempt']<120: raise DomainError('VERIFICATION_BUSY')
            if now-row['last_attempt']<10: raise DomainError('VERIFICATION_RATE_LIMIT')
            c.execute('UPDATE kyc_profiles SET operation=?,last_attempt=? WHERE user_id=?',(op,now,user))
        try:
            result=self.provider.result(row['reference'])
            status=evaluate(result,row['reference'],row['method'])
            if status=='approved':
                person=government_identity(result,row['method'])
                if any(not isinstance(person.get(k),str) or person[k].strip().casefold()!=identity[k].strip().casefold() for k in ('first_name','last_name')):
                    status='action_required'
        except Exception:
            with self.store.tx() as c:
                c.execute('UPDATE kyc_profiles SET operation=NULL WHERE user_id=? AND operation=?',(user,op))
            raise KYCProviderError('PROVIDER_UNAVAILABLE') from None
        with self.store.tx() as c:
            current=self.store._one(c,'SELECT * FROM kyc_profiles WHERE user_id=?',(user,))
            if current['operation']!=op or current['reference']!=row['reference']:
                raise DomainError('VERIFICATION_SUPERSEDED')
            c.execute('UPDATE kyc_profiles SET status=?,operation=NULL WHERE user_id=?',(status,user))
            c.execute('UPDATE users SET eligible=? WHERE id=?',(int(status=='approved'),user))
            if status!=current['status']:
                audit(c,'system','kyc_provider','kyc_'+status,user)
                c.execute('INSERT OR IGNORE INTO notifications(user_id,event,reference) VALUES (?,?,?)',(user,'kyc_'+status,row['reference']))
        return self.status(user)

    def invalidate(self,user):
        """Trusted operator only; no public override or manual approval."""
        with self.store.tx() as c:
            self.store._one(c,'SELECT user_id FROM kyc_profiles WHERE user_id=?',(user,))
            c.execute("UPDATE kyc_profiles SET status='reverification_required',operation=NULL,ucode=NULL WHERE user_id=?",(user,))
            c.execute('UPDATE users SET eligible=0 WHERE id=?',(user,))
            audit(c,'system','kyc_operator','kyc_reverification_required',user)
