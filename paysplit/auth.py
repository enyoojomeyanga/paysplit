"""Credential lifecycle, isolated from financial eligibility."""
import hashlib
import logging
import os
import secrets
import time
from threading import BoundedSemaphore
from uuid import uuid4

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError, InvalidHashError
from email_validator import validate_email, EmailNotValidError

from .administration import audit

logger = logging.getLogger(__name__)
HASHER = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1, type=Type.ID)
HASH_SLOTS = BoundedSemaphore(4)
VERIFY_TTL = 1800
RESET_TTL = 900
SESSION_TTL = 28800

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS auth_identities(
        id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE,
        first_name TEXT NOT NULL, last_name TEXT NOT NULL, password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('customer','admin')),
        verified_at BIGINT, active BIGINT NOT NULL DEFAULT 1 CHECK(active IN (0,1)))""",
    """CREATE TABLE IF NOT EXISTS auth_challenges(
        digest TEXT PRIMARY KEY, identity_id TEXT NOT NULL REFERENCES auth_identities(id),
        purpose TEXT NOT NULL CHECK(purpose IN ('verify','reset')),
        expires_at BIGINT NOT NULL, used_at BIGINT)""",
    """CREATE TABLE IF NOT EXISTS auth_sessions(
        digest TEXT PRIMARY KEY, identity_id TEXT NOT NULL REFERENCES auth_identities(id),
        expires_at BIGINT NOT NULL, revoked_at BIGINT)""",
    """CREATE TABLE IF NOT EXISTS auth_throttle(
        bucket TEXT PRIMARY KEY, started_at BIGINT NOT NULL, count BIGINT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS auth_session_owner ON auth_sessions(identity_id)",
    "CREATE INDEX IF NOT EXISTS auth_challenge_owner ON auth_challenges(identity_id,purpose)",
)


class AuthError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.status = status


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def email_address(value):
    try:
        return validate_email(value, check_deliverability=False).normalized.casefold()
    except EmailNotValidError:
        raise AuthError('INVALID_EMAIL', 422) from None


def password_hash(password):
    if not isinstance(password,str) or not 15 <= len(password) <= 128:
        raise AuthError('PASSWORD_LENGTH', 422)
    with HASH_SLOTS:
        return HASHER.hash(password)


def matches(encoded, password):
    if not isinstance(password,str) or len(password)>128:
        return False
    with HASH_SLOTS:
        try:
            return HASHER.verify(encoded,password)
        except (VerificationError, InvalidHashError):
            return False


def allowed_emails_from_env():
    """Explicit invite-only access for the hosted assessment sandbox."""
    value=os.environ.get('PAYSPLIT_ALLOWED_EMAILS')
    if value is None: return None
    entries=value.split(',')
    if not 1<=len(entries)<=20 or any(not item.strip() for item in entries):
        raise ValueError('Invalid sandbox email allowlist')
    return frozenset(email_address(item.strip()) for item in entries)


class Auth:
    def __init__(self, store, mailer, *, clock=time.time, allowed_emails=None):
        self.store, self.mailer, self.clock = store, mailer, clock
        self.dummy_hash = password_hash(secrets.token_urlsafe(32))
        self.allowed_emails = None if allowed_emails is None else frozenset(email_address(e) for e in allowed_emails)

    def invited(self,email):
        return self.allowed_emails is None or email in self.allowed_emails

    def migrate(self):
        with self.store.tx() as c:
            for statement in SCHEMA:
                c.execute(statement)

    def now(self):
        return int(self.clock())

    def throttle(self, action, email, client):
        now = self.now()
        # Separate durable account and peer limits; never trust arbitrary forwarded headers.
        allowed = True
        with self.store.tx() as c:
            for dimension, value, limit in (('account',email,5), ('peer',client,30)):
                bucket = digest(action + ':' + dimension + ':' + value)
                row = c.execute('SELECT * FROM auth_throttle WHERE bucket=?',(bucket,)).fetchone()
                if not row:
                    c.execute('INSERT INTO auth_throttle VALUES (?,?,1)',(bucket,now))
                elif row['started_at']+900 <= now:
                    c.execute('UPDATE auth_throttle SET started_at=?,count=1 WHERE bucket=?',(now,bucket))
                elif row['count']>=limit:
                    allowed=False
                else:
                    c.execute('UPDATE auth_throttle SET count=count+1 WHERE bucket=?',(bucket,))
        if not allowed:
            raise AuthError('RATE_LIMITED',429)

    def _challenge(self,c,identity,purpose):
        now=self.now()
        token=secrets.token_urlsafe(32)
        c.execute('UPDATE auth_challenges SET used_at=? WHERE identity_id=? AND purpose=? AND used_at IS NULL',(now,identity,purpose))
        c.execute('INSERT INTO auth_challenges VALUES (?,?,?,?,NULL)',(digest(token),identity,purpose,now+(VERIFY_TTL if purpose=='verify' else RESET_TTL)))
        return token

    def _send(self,email,purpose,token=None):
        if not self.invited(email): return
        try:
            self.mailer.send(email,purpose,token)
        except Exception:
            # Never log credentials, recipient addresses, codes, or SMTP exceptions.
            logger.warning('auth_mail_delivery_failed',extra={'purpose':purpose})

    def register(self,email,first,last,password,confirm,client):
        email=email_address(email)
        if not self.invited(email): raise AuthError('SANDBOX_INVITE_REQUIRED',403)
        if password!=confirm:
            raise AuthError('PASSWORD_MISMATCH',422)
        if not (1<=len(first.strip())<=80 and 1<=len(last.strip())<=80):
            raise AuthError('INVALID_NAME',422)
        self.throttle('register',email,client)
        encoded=password_hash(password)
        token=None
        with self.store.tx() as c:
            row=c.execute('SELECT id FROM auth_identities WHERE email=?',(email,)).fetchone()
            if not row:
                identity=str(uuid4())
                c.execute("INSERT INTO auth_identities(id,email,first_name,last_name,password_hash,role) VALUES (?,?,?,?,?,'customer')",(identity,email,first.strip(),last.strip(),encoded))
                c.execute('INSERT INTO users(id,eligible) VALUES (?,0)',(identity,))
                for kind in ('salary','reserved'):
                    c.execute('INSERT INTO accounts(id,user_id,kind) VALUES (?,?,?)',(kind+':'+identity,identity,kind))
                token=self._challenge(c,identity,'verify')
                audit(c,'customer',identity,'registered',identity)
        if token:
            self._send(email,'verify',token)

    def provision_admin(self,email,first,last,password):
        """Trusted operator only. No public admin signup or role field."""
        email=email_address(email)
        if not self.invited(email): raise AuthError('SANDBOX_INVITE_REQUIRED',403)
        if not (1<=len(first.strip())<=80 and 1<=len(last.strip())<=80):
            raise AuthError('INVALID_NAME',422)
        encoded=password_hash(password)
        identity=str(uuid4())
        with self.store.tx() as c:
            c.execute("INSERT INTO auth_identities(id,email,first_name,last_name,password_hash,role) VALUES (?,?,?,?,?,'admin')",(identity,email,first.strip(),last.strip(),encoded))
            c.execute('INSERT INTO administrators(id,active) VALUES (?,1)',(identity,))
            token=self._challenge(c,identity,'verify')
            audit(c,'system','operator','admin_provisioned',identity)
        self._send(email,'verify',token)
        return identity

    def request_challenge(self,email,purpose,client):
        email=email_address(email)
        self.throttle(purpose,email,client)
        if not self.invited(email): return
        token=None
        with self.store.tx() as c:
            row=c.execute('SELECT * FROM auth_identities WHERE email=? AND active=1',(email,)).fetchone()
            if row and ((purpose=='verify' and row['verified_at'] is None) or (purpose=='reset' and row['verified_at'] is not None)):
                token=self._challenge(c,row['id'],purpose)
        if token:
            self._send(email,purpose,token)

    def _consume(self,c,token,purpose):
        row=c.execute("""SELECT t.identity_id,i.email FROM auth_challenges t JOIN auth_identities i ON i.id=t.identity_id
            WHERE t.digest=? AND t.purpose=? AND t.used_at IS NULL AND t.expires_at>? AND i.active=1""",(digest(token),purpose,self.now())).fetchone()
        if not row or not self.invited(row['email']):
            raise AuthError('INVALID_OR_EXPIRED_TOKEN',400)
        c.execute('UPDATE auth_challenges SET used_at=? WHERE digest=?',(self.now(),digest(token)))
        return row['identity_id']

    def verify(self,token,client):
        self.throttle('consume_verify','token:'+digest(token),client)
        with self.store.tx() as c:
            identity=self._consume(c,token,'verify')
            c.execute('UPDATE auth_identities SET verified_at=? WHERE id=?',(self.now(),identity))
            audit(c,'system',identity,'email_verified',identity)

    def login(self,email,password,client):
        email=email_address(email)
        self.throttle('login',email,client)
        if not self.invited(email): raise AuthError('INVALID_CREDENTIALS',401)
        with self.store.connect() as c:
            row=c.execute('SELECT * FROM auth_identities WHERE email=? AND active=1',(email,)).fetchone()
        if not matches(row['password_hash'] if row else self.dummy_hash,password) or not row:
            raise AuthError('INVALID_CREDENTIALS',401)
        if row['verified_at'] is None:
            raise AuthError('EMAIL_VERIFICATION_REQUIRED',403)
        token=secrets.token_urlsafe(32)
        now=self.now()
        with self.store.tx() as c:
            current=c.execute('SELECT * FROM auth_identities WHERE id=? AND active=1',(row['id'],)).fetchone()
            if not current or current['password_hash']!=row['password_hash'] or current['verified_at'] is None:
                raise AuthError('INVALID_CREDENTIALS',401)
            if current['role']=='admin' and not c.execute('SELECT 1 FROM administrators WHERE id=? AND active=1',(row['id'],)).fetchone():
                raise AuthError('INVALID_CREDENTIALS',401)
            c.execute('INSERT INTO auth_sessions VALUES (?,?,?,NULL)',(digest(token),row['id'],now+SESSION_TTL))
            audit(c,row['role'],row['id'],'login',row['id'])
        self._send(email,'login')
        return {'access_token':token,'token_type':'bearer','expires_in':SESSION_TTL,'role':row['role']}

    def resolve(self,token,role=None):
        if not isinstance(token,str) or not 32<=len(token)<=128 or not token.isascii():
            raise AuthError('UNAUTHENTICATED',401)
        with self.store.connect() as c:
            row=c.execute("""SELECT i.id,i.email,i.first_name,i.last_name,i.role FROM auth_sessions s
                JOIN auth_identities i ON i.id=s.identity_id WHERE s.digest=? AND s.revoked_at IS NULL
                AND s.expires_at>? AND i.active=1 AND i.verified_at IS NOT NULL""",(digest(token),self.now())).fetchone()
            if not row or not self.invited(row['email']):
                raise AuthError('UNAUTHENTICATED',401)
            if role and row['role']!=role:
                raise AuthError('ROLE_REQUIRED',403)
            if row['role']=='admin' and not c.execute('SELECT 1 FROM administrators WHERE id=? AND active=1',(row['id'],)).fetchone():
                raise AuthError('ROLE_REQUIRED',403)
            return dict(row)

    def logout(self,token):
        identity=self.resolve(token)
        with self.store.tx() as c:
            c.execute('UPDATE auth_sessions SET revoked_at=? WHERE digest=? AND revoked_at IS NULL',(self.now(),digest(token)))
            audit(c,identity['role'],identity['id'],'logout',identity['id'])

    def reset(self,token,password,confirm,client):
        if password!=confirm:
            raise AuthError('PASSWORD_MISMATCH',422)
        self.throttle('consume_reset','token:'+digest(token),client)
        encoded=password_hash(password)
        now=self.now()
        with self.store.tx() as c:
            identity=self._consume(c,token,'reset')
            c.execute('UPDATE auth_identities SET password_hash=? WHERE id=?',(encoded,identity))
            c.execute('UPDATE auth_sessions SET revoked_at=? WHERE identity_id=? AND revoked_at IS NULL',(now,identity))
            audit(c,'system',identity,'password_reset',identity)
