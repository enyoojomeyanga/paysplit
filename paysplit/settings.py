"""Reauthenticated password and administrator profile settings."""
from .auth import AuthError,matches,password_hash
from .administration import audit
import re

DDL="""CREATE TABLE IF NOT EXISTS admin_profile(
 admin_id TEXT PRIMARY KEY REFERENCES administrators(id),phone TEXT NOT NULL)"""

class Settings:
    def __init__(self,auth):
        self.auth,self.store=auth,auth.store

    def migrate(self):
        with self.store.tx() as c: c.execute(DDL)

    def _authenticate(self,identity,password,peer):
        self.auth.throttle('settings',identity['email'],peer)
        with self.store.connect() as c:
            row=self.store._one(c,'SELECT password_hash FROM auth_identities WHERE id=? AND active=1',(identity['id'],))
        if not matches(row['password_hash'],password): raise AuthError('INVALID_CREDENTIALS',403)
        return row['password_hash']

    def change_password(self,identity,current,new,confirm,peer):
        if new!=confirm: raise AuthError('PASSWORD_MISMATCH',422)
        old=self._authenticate(identity,current,peer)
        encoded=password_hash(new)
        with self.store.tx() as c:
            row=self.store._one(c,'SELECT password_hash FROM auth_identities WHERE id=? AND active=1',(identity['id'],))
            if row['password_hash']!=old: raise AuthError('CREDENTIALS_CHANGED',409)
            c.execute('UPDATE auth_identities SET password_hash=? WHERE id=?',(encoded,identity['id']))
            c.execute('UPDATE auth_sessions SET revoked_at=? WHERE identity_id=? AND revoked_at IS NULL',(self.auth.now(),identity['id']))
            audit(c,identity['role'],identity['id'],'password_changed',identity['id'])
        return {'status':'password_changed','sign_in_required':True}

    def admin_profile(self,identity):
        if identity['role']!='admin': raise AuthError('ROLE_REQUIRED',403)
        with self.store.connect() as c:
            self.store._one(c,'SELECT id FROM administrators WHERE id=? AND active=1',(identity['id'],))
            row=c.execute('SELECT phone FROM admin_profile WHERE admin_id=?',(identity['id'],)).fetchone()
        return {**identity,'phone':row['phone'] if row else None}

    def edit_admin(self,identity,password,first,last,phone,peer):
        if identity['role']!='admin': raise AuthError('ROLE_REQUIRED',403)
        if not 1<=len(first.strip())<=80 or not 1<=len(last.strip())<=80: raise AuthError('INVALID_NAME',422)
        phone=phone.strip()
        if re.fullmatch(r'0[789][01][0-9]{8}',phone): phone='+234'+phone[1:]
        if not re.fullmatch(r'\+234[789][01][0-9]{8}',phone): raise AuthError('INVALID_PHONE',422)
        old=self._authenticate(identity,password,peer)
        with self.store.tx() as c:
            self.store._one(c,'SELECT id FROM administrators WHERE id=? AND active=1',(identity['id'],))
            row=self.store._one(c,'SELECT password_hash FROM auth_identities WHERE id=? AND active=1',(identity['id'],))
            if row['password_hash']!=old: raise AuthError('CREDENTIALS_CHANGED',409)
            c.execute('UPDATE auth_identities SET first_name=?,last_name=? WHERE id=?',(first.strip(),last.strip(),identity['id']))
            c.execute('INSERT INTO admin_profile VALUES (?,?) ON CONFLICT(admin_id) DO UPDATE SET phone=excluded.phone',(identity['id'],phone))
            audit(c,'admin',identity['id'],'admin_profile_updated',identity['id'])
        return {'status':'updated'}
