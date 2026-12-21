"""Wallet-mode configuration, separate from financial journals."""
from datetime import datetime,timezone,timedelta
from uuid import uuid4
from .domain import DomainError,minor,expected_date
from .administration import audit

CATEGORIES={'wallet':('Savings','Emergency','Rent','Bills','Education','Travel','Investment','Other'),
 'beneficiary':('Family','Personal','Rent','Utilities','Education','Bills','Other')}
DDL=(
"""CREATE TABLE IF NOT EXISTS hp_rule_names(
 destination_id TEXT PRIMARY KEY REFERENCES destinations(id), name TEXT NOT NULL)""",
"""CREATE TABLE IF NOT EXISTS hp_destination_details(
 destination_id TEXT PRIMARY KEY REFERENCES destinations(id),
 name TEXT NOT NULL, category TEXT NOT NULL, target BIGINT,
 description TEXT NOT NULL, narration TEXT NOT NULL, created_at TEXT NOT NULL,
 archived BIGINT NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),
 CHECK(target IS NULL OR target>0))""",
"""CREATE TABLE IF NOT EXISTS hp_preferences(
 user_id TEXT PRIMARY KEY REFERENCES users(id),
 salary_day BIGINT CHECK(salary_day BETWEEN 1 AND 31),
 optional_reminders BIGINT NOT NULL DEFAULT 1 CHECK(optional_reminders IN (0,1)))""",
)
def now():
    return datetime.now(timezone.utc)

class Configuration:
    def __init__(self,ledger,*,clock=now):
        self.ledger,self.store,self.clock=ledger,ledger.store,clock

    def migrate(self):
        with self.store.tx() as c:
            for sql in DDL: c.execute(sql)
            # Historical destination IDs remain forever. A removed destination
            # cannot acquire or reactivate a rule through the older API.
            if hasattr(self.store,'schema'):
                c.execute("""CREATE OR REPLACE FUNCTION hp_archived_rule_guard() RETURNS trigger LANGUAGE plpgsql AS $guard$
                  BEGIN IF EXISTS(SELECT 1 FROM hp_destination_details WHERE destination_id=NEW.destination_id AND archived=1)
                  THEN RAISE EXCEPTION 'archived destination' USING ERRCODE='23514'; END IF; RETURN NEW; END; $guard$""")
                c.execute('DROP TRIGGER IF EXISTS hp_archived_rule ON rules')
                c.execute('CREATE TRIGGER hp_archived_rule BEFORE INSERT OR UPDATE ON rules FOR EACH ROW EXECUTE FUNCTION hp_archived_rule_guard()')
            else:
                for op in ('INSERT','UPDATE'):
                    c.execute('CREATE TRIGGER IF NOT EXISTS hp_archived_rule_'+op.lower()+' BEFORE '+op+' ON rules WHEN EXISTS(SELECT 1 FROM hp_destination_details WHERE destination_id=NEW.destination_id AND archived=1) BEGIN SELECT RAISE(ABORT,\'archived destination\'); END')

            if hasattr(self.store,'schema'):
                c.execute("""CREATE OR REPLACE FUNCTION hp_archived_recipient_guard() RETURNS trigger LANGUAGE plpgsql AS $guard$
                    BEGIN IF EXISTS(SELECT 1 FROM hp_destination_details WHERE destination_id=NEW.destination_id AND archived=1)
                    THEN RAISE EXCEPTION 'archived recipient' USING ERRCODE='23514'; END IF; RETURN NEW; END; $guard$""")
                c.execute('DROP TRIGGER IF EXISTS hp_archived_recipient ON hp_recipient')
                c.execute('CREATE TRIGGER hp_archived_recipient BEFORE INSERT OR UPDATE ON hp_recipient FOR EACH ROW EXECUTE FUNCTION hp_archived_recipient_guard()')
            else:
                for op in ('INSERT','UPDATE'):
                    c.execute('CREATE TRIGGER IF NOT EXISTS hp_archived_recipient_'+op.lower()+' BEFORE '+op+' ON hp_recipient WHEN EXISTS(SELECT 1 FROM hp_destination_details WHERE destination_id=NEW.destination_id AND archived=1) BEGIN SELECT RAISE(ABORT,\'archived recipient\'); END')

    @staticmethod
    def validate(kind,name,category,target,description,narration):
        if kind not in CATEGORIES or category not in CATEGORIES[kind]:
            raise DomainError('INVALID_CATEGORY')
        if not isinstance(name,str) or not 1<=len(name.strip())<=80:
            raise DomainError('INVALID_DESTINATION_NAME')
        if not isinstance(description,str) or len(description)>500 or not isinstance(narration,str) or len(narration)>100:
            raise DomainError('INVALID_DESTINATION_TEXT')
        if target is not None:
            if kind!='wallet': raise DomainError('INVALID_TARGET')
            minor(target)
        if kind=='wallet' and narration: raise DomainError('INVALID_NARRATION')
        return name.strip(),category,target,description.strip(),narration.strip()

    def create(self,user,kind,name,category,target=None,description='',narration=''):
        fields=self.validate(kind,name,category,target,description,narration)
        dest=str(uuid4())
        with self.store.tx() as c:
            self.store._one(c,'SELECT id FROM users WHERE id=?',(user,))
            c.execute('INSERT INTO destinations VALUES (?,?,?)',(dest,user,kind))
            if kind=='wallet':
                c.execute('INSERT INTO accounts(id,user_id,kind) VALUES (?,?,?)',('wallet:'+dest,user,kind))
            c.execute('INSERT INTO hp_destination_details VALUES (?,?,?,?,?,?,?,0)',(dest,*fields,self.clock().isoformat()))
            audit(c,'customer',user,'hp_destination_created',dest)
        return self.detail(user,dest)

    def update(self,user,dest,name,category,target=None,description='',narration=''):
        with self.store.tx() as c:
            d=self.store._one(c,'SELECT kind FROM destinations WHERE id=? AND user_id=?',(dest,user))
            fields=self.validate(d['kind'],name,category,target,description,narration)
            row=c.execute('SELECT archived FROM hp_destination_details WHERE destination_id=?',(dest,)).fetchone()
            if row and row['archived']: raise DomainError('NOT_FOUND')
            if row:
                c.execute('UPDATE hp_destination_details SET name=?,category=?,target=?,description=?,narration=? WHERE destination_id=?',(*fields,dest))
            else:
                c.execute('INSERT INTO hp_destination_details VALUES (?,?,?,?,?,?,?,0)',(dest,*fields,self.clock().isoformat()))
            audit(c,'customer',user,'hp_destination_updated',dest)
        return self.detail(user,dest)

    def archive(self,user,dest):
        with self.store.tx() as c:
            d=self.store._one(c,'SELECT kind FROM destinations WHERE id=? AND user_id=?',(dest,user))
            old=c.execute('SELECT archived FROM hp_destination_details WHERE destination_id=?',(dest,)).fetchone()
            if old and old['archived']: return
            if d['kind']=='wallet' and self.store._balance(c,'wallet:'+dest):
                raise DomainError('NONZERO_WALLET')
            if (c.execute("SELECT 1 FROM hp_allocation WHERE destination_id=? AND status IN ('waiting','reserved')",(dest,)).fetchone()
                or c.execute("SELECT 1 FROM allocations WHERE destination_id=? AND status IN ('waiting','pending','unknown')",(dest,)).fetchone()):
                raise DomainError('PENDING_DESTINATION_ACTIVITY')
            c.execute('UPDATE rules SET active=0 WHERE destination_id=?',(dest,))
            c.execute('UPDATE hp_recipient SET approved=0 WHERE destination_id=?',(dest,))
            c.execute('UPDATE hp_auto_policy SET enabled=0 WHERE user_id=?',(user,))
            if old: c.execute('UPDATE hp_destination_details SET archived=1 WHERE destination_id=?',(dest,))
            else: c.execute('INSERT INTO hp_destination_details VALUES (?,?,?,?,?,?,?,1)',(dest,dest,'Other',None,'','',self.clock().isoformat()))
            audit(c,'customer',user,'hp_destination_archived',dest)

    def _detail(self,c,user,dest):
        d=dict(self.store._one(c,"""SELECT d.id,d.kind,m.name,m.category,m.target,m.description,m.narration,m.created_at
            FROM destinations d LEFT JOIN hp_destination_details m ON m.destination_id=d.id
            WHERE d.id=? AND d.user_id=? AND COALESCE(m.archived,0)=0""",(dest,user)))
        d['name']=d['name'] or dest
        rule=c.execute('SELECT id,method,value,priority,active FROM rules WHERE destination_id=?',(dest,)).fetchone()
        d['rule']=dict(rule) if rule else None
        if rule:
            named=c.execute('SELECT name FROM hp_rule_names WHERE destination_id=?',(dest,)).fetchone()
            d['rule']['name']=named['name'] if named else ''
        activity=[dict(r) for r in c.execute("""SELECT a.id,r.cycle,a.requested,a.status,i.actual_fee
            FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id LEFT JOIN hp_intent i ON i.allocation_id=a.id
            WHERE r.user_id=? AND a.destination_id=? ORDER BY r.cycle DESC,a.id LIMIT 20""",(user,dest))]
        d['activity']=activity
        if d['kind']=='wallet':
            balance=self.store._balance(c,'wallet:'+dest)
            d['balance_minor']=balance
            d['allocated_minor']=c.execute("SELECT COALESCE(SUM(requested),0) FROM hp_allocation WHERE destination_id=? AND status='successful'",(dest,)).fetchone()[0]
            d['pending_minor']=c.execute("SELECT COALESCE(SUM(requested),0) FROM hp_allocation WHERE destination_id=? AND status='waiting'",(dest,)).fetchone()[0]
            d['progress_basis_points']=balance*10000//d['target'] if d['target'] else None
        else:
            r=c.execute('SELECT bank_code,account_number,account_name,approved FROM hp_recipient WHERE destination_id=? AND user_id=?',(dest,user)).fetchone()
            d['recipient']={'bank_code':r['bank_code'],'account_number_masked':'******'+r['account_number'][-4:],
                            'account_name':r['account_name'],'approved':bool(r['approved'])} if r else None
        return d

    def detail(self,user,dest):
        with self.store.connect() as c:
            c.execute('BEGIN')
            return self._detail(c,user,dest)

    def list(self,user,kind,limit=50,offset=0):
        if kind not in CATEGORIES: raise DomainError('INVALID_DESTINATION_KIND')
        with self.store.connect() as c:
            c.execute('BEGIN')
            ids=c.execute("""SELECT d.id FROM destinations d LEFT JOIN hp_destination_details m ON m.destination_id=d.id
                WHERE d.user_id=? AND d.kind=? AND COALESCE(m.archived,0)=0 ORDER BY d.id LIMIT ? OFFSET ?""",(user,kind,limit,offset)).fetchall()
            return [self._detail(c,user,r['id']) for r in ids]

    def preferences(self,user):
        with self.store.connect() as c:
            self.store._one(c,'SELECT id FROM users WHERE id=?',(user,))
            row=c.execute('SELECT * FROM hp_preferences WHERE user_id=?',(user,)).fetchone()
        day=row['salary_day'] if row else None
        today=self.clock().astimezone(timezone(timedelta(hours=1))).date()
        estimate=expected_date(day,today).isoformat() if day is not None else None
        return {'salary_day':day,'next_expected_salary_date':estimate,'next_expected_split_date':estimate,
                'estimate_only':True,'optional_reminders':bool(row['optional_reminders']) if row else True,
                'mandatory_notices_enabled':True}

    def set_preferences(self,user,day,reminders):
        if type(day) is not int or not 1<=day<=31 or type(reminders) is not bool:
            raise DomainError('INVALID_PREFERENCES')
        with self.store.tx() as c:
            self.store._one(c,'SELECT id FROM users WHERE id=?',(user,))
            c.execute("""INSERT INTO hp_preferences VALUES (?,?,?) ON CONFLICT(user_id)
               DO UPDATE SET salary_day=excluded.salary_day,optional_reminders=excluded.optional_reminders""",(user,day,int(reminders)))
            audit(c,'customer',user,'hp_preferences_updated',user)
        return self.preferences(user)
