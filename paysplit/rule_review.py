"""Review a rule against current configuration before atomic activation.

The existing rule endpoint remains compatible. This is the reviewed wallet-mode
workflow; no journal or provider request is made by reviewing or saving a rule.
"""
import hashlib
import json
from uuid import uuid4
from .domain import DomainError,Rule
from .administration import audit

class RuleReview:
    def __init__(self,ledger):
        self.store=ledger.store

    def _review(self,c,user,destination,method,value,priority,active,name):
        d=self.store._one(c,"""SELECT d.id,d.kind,COALESCE(m.name,d.id) AS name
            FROM destinations d LEFT JOIN hp_destination_details m ON m.destination_id=d.id
            WHERE d.id=? AND d.user_id=? AND COALESCE(m.archived,0)=0""",(destination,user))
        old=c.execute('SELECT * FROM rules WHERE destination_id=?',(destination,)).fetchone()
        current=dict(old) if old else None
        named=c.execute('SELECT name FROM hp_rule_names WHERE destination_id=?',(destination,)).fetchone()
        current_name=named['name'] if named else ''
        if name is not None and (not isinstance(name,str) or len(name.strip())>80):
            raise DomainError('INVALID_RULE_NAME')
        # Legacy callers may omit the display name; never erase a saved name.
        name=(name.strip() if name else '') or current_name
        Rule(current['id'] if current else 'new-rule',destination,d['kind'],method,value,priority,1,active)
        eligible=bool(self.store._one(c,'SELECT eligible FROM users WHERE id=?',(user,))['eligible'])
        if active and not eligible: raise DomainError('FINANCIAL_ACTION_BLOCKED')
        recipient=None
        if d['kind']=='beneficiary':
            r=c.execute('SELECT approved FROM hp_recipient WHERE user_id=? AND destination_id=?',(user,destination)).fetchone()
            recipient=bool(r and r['approved'])
            if active and not recipient: raise DomainError('RECIPIENT_APPROVAL_REQUIRED')
        proposed={'method':method,'value':value,'priority':priority,'active':active}
        snapshot={'user':user,'destination':destination,'kind':d['kind'],'destination_name':d['name'],
            'current':current,'current_name':current_name,'proposed':proposed,'name':name,'eligible':eligible,'recipient_approved':recipient}
        revision=hashlib.sha256(json.dumps(snapshot,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        return {**snapshot,'revision':revision,'changes_automatic_consent':current is None or any(current[k]!=v for k,v in proposed.items())}

    def review(self,user,destination,method,value,priority,active,name=None):
        with self.store.connect() as c:
            c.execute('BEGIN')
            return self._review(c,user,destination,method,value,priority,active,name)

    def save(self,user,destination,method,value,priority,active,revision,name=None):
        with self.store.tx() as c:
            reviewed=self._review(c,user,destination,method,value,priority,active,name)
            if reviewed['revision']!=revision: raise DomainError('PREVIEW_STALE')
            old=reviewed['current']
            if old:
                rule_id=old['id']
                c.execute('UPDATE rules SET method=?,value=?,priority=?,active=? WHERE id=?',
                          (method,value,priority,int(active),rule_id))
            else:
                rule_id='rule-'+uuid4().hex
                c.execute('INSERT INTO rules(id,destination_id,method,value,priority,active) VALUES (?,?,?,?,?,?)',
                          (rule_id,destination,method,value,priority,int(active)))
            if reviewed['name']:
                c.execute('INSERT INTO hp_rule_names VALUES (?,?) ON CONFLICT(destination_id) DO UPDATE SET name=excluded.name',(destination,reviewed['name']))
            # Authorization must be granted again after material rule changes.
            if reviewed['changes_automatic_consent']:
                c.execute('UPDATE hp_auto_policy SET enabled=0 WHERE user_id=?',(user,))
            audit(c,'customer',user,'hp_reviewed_rule_saved',rule_id)
            return {'id':rule_id,'destination_id':destination,'name':reviewed['name'],**reviewed['proposed']}
