"""HTTP projections and isolated local admin credentials."""
from datetime import date
from typing import Annotated, Literal
import secrets
from fastapi import Depends, HTTPException, Query, Path
from fastapi.responses import Response
from fastapi.security import HTTPAuthorizationCredentials
from . import reporting as r
from . import administration as a
from .domain import DomainError

Kind=Literal['salary','wallet_allocation','beneficiary_transfer']
Status=Literal['successful','failed','waiting','pending','unknown','skipped_zero','skipped_insufficient']
Id=Annotated[str,Path(pattern=r'^[A-Za-z0-9_-]{1,100}$')]
Limit=Annotated[int,Query(ge=1,le=100)]
Offset=Annotated[int,Query(ge=0,le=100000)]
Search=Annotated[str|None,Query(max_length=100)]
Cycle=Annotated[str|None,Query(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')]


def register_reporting(app,store,principal,bearer,customer_tokens,admin_tokens,*,auth=None):
    if not isinstance(admin_tokens,dict) or any(not isinstance(t,str) or len(t)<32 or not t.isascii() or any(ch.isspace() for ch in t) or not isinstance(u,str) for t,u in admin_tokens.items()) or set(admin_tokens)&set(customer_tokens):
        raise ValueError('Invalid or overlapping local administrator credentials')
    admin_tokens=dict(admin_tokens)
    User=Annotated[str,Depends(principal)]
    def administrator(credentials: Annotated[HTTPAuthorizationCredentials|None,Depends(bearer)]):
        token=credentials.credentials if credentials else ''
        if auth is not None:
            return auth.resolve(token,'admin')['id']
        if token.isascii():
            for expected,admin in admin_tokens.items():
                if secrets.compare_digest(token,expected):
                    with store.connect() as c:
                        if c.execute('SELECT 1 FROM administrators WHERE id=? AND active=1',(admin,)).fetchone(): return admin
                    raise HTTPException(403,'ADMIN_REQUIRED')
            if any(secrets.compare_digest(token,t) for t in customer_tokens): raise HTTPException(403,'ADMIN_REQUIRED')
        raise HTTPException(401,'UNAUTHENTICATED',headers={'WWW-Authenticate':'Bearer'})
    Admin=Annotated[str,Depends(administrator)]
    def admin_check(c,admin,action,target):
        if not c.execute('SELECT 1 FROM administrators WHERE id=? AND active=1',(admin,)).fetchone(): raise HTTPException(403,'ADMIN_REQUIRED')
        a.audit(c,'admin',admin,action,target)
    def document(data,media,name):
        return Response(data,media_type=media,headers={'Content-Disposition':f'attachment; filename="{name}"','Cache-Control':'no-store'})
    @app.get('/v1/me/summary')
    def my_summary(user: User):
        with store.connect() as c:
            c.execute('BEGIN'); return r.summary(c,store,user)
    @app.get('/v1/transactions')
    def transactions(user: User,kind: Kind|None=None,status: Status|None=None,search: Search=None,cycle: Cycle=None,limit: Limit=50,offset: Offset=0):
        with store.connect() as c: return r.history(c,user,kind=kind,status=status,search=search,cycle=cycle,limit=limit,offset=offset)
    @app.get('/v1/transactions/{kind}/{reference}')
    def transaction(kind: Kind,reference: Id,user: User):
        with store.connect() as c: return r.detail(c,store,user,kind,reference)
    @app.get('/v1/transactions/{kind}/{reference}/receipt.pdf')
    def receipt(kind: Kind,reference: Id,user: User):
        with store.connect() as c: row=r.detail(c,store,user,kind,reference)
        if row['status']!='successful': raise HTTPException(409,'RECEIPT_NOT_AVAILABLE')
        return document(r.receipt_pdf(row),'application/pdf','receipt.pdf')
    @app.get('/v1/statements/{format}')
    def statements(format: Literal['json','csv','pdf'],user: User,start: date|None=None,end: date|None=None):
        with store.connect() as c:
            c.execute('BEGIN')
            try: report=r.statement(c,user,start=start,end=end)
            except DomainError as exc:
                if str(exc)=='LEGACY_DATES_UNAVAILABLE': raise HTTPException(409,str(exc)) from None
                raise
        if format=='json': return report
        if format=='csv': return document(r.as_csv(report),'text/csv','statement.csv')
        return document(r.statement_pdf(report),'application/pdf','statement.pdf')
    @app.get('/v1/notifications')
    def notifications(user: User,unread: bool=False,limit: Limit=50,offset: Offset=0):
        with store.connect() as c:
            sql='SELECT id,event,reference,recorded_at,read_at FROM notifications WHERE user_id=?'+(' AND read_at IS NULL' if unread else '')+' ORDER BY id DESC LIMIT ? OFFSET ?'
            return [dict(x) for x in c.execute(sql,(user,limit,offset))]
    @app.put('/v1/notifications/{notification_id}/read')
    def read_notification(notification_id: Annotated[int,Path(ge=1,le=2**63-1)],user: User):
        with store.tx() as c:
            store._one(c,'SELECT id FROM notifications WHERE id=? AND user_id=?',(notification_id,user))
            c.execute("UPDATE notifications SET read_at=COALESCE(read_at,strftime('%Y-%m-%dT%H:%M:%fZ','now')) WHERE id=? AND user_id=?",(notification_id,user))
            return dict(store._one(c,'SELECT id,event,reference,recorded_at,read_at FROM notifications WHERE id=?',(notification_id,)))
    @app.get('/v1/me/export')
    def export_user(user: User):
        with store.connect() as c:
            c.execute('BEGIN')
            # Bound the local synchronous export; never silently truncate it.
            count=c.execute('SELECT COUNT(*) FROM reporting_activity WHERE user_id=?',(user,)).fetchone()[0]
            if count>10000: raise HTTPException(409,'EXPORT_TOO_LARGE')
            return {'environment':'local-fixture','user_id':user,'summary':r.summary(c,store,user),
                    'destinations':[dict(x) for x in c.execute('SELECT id,kind FROM destinations WHERE user_id=? ORDER BY id',(user,))],
                    'rules':[dict(x) for x in c.execute('SELECT r.id,r.destination_id,r.method,r.value,r.priority,r.active FROM rules r JOIN destinations d ON d.id=r.destination_id WHERE d.user_id=? ORDER BY r.seq',(user,))],
                    'transactions':r.history(c,user,limit=10000),'statement':r.statement(c,user),
                    'notifications':[dict(x) for x in c.execute('SELECT id,event,reference,recorded_at,read_at FROM notifications WHERE user_id=? ORDER BY id',(user,))]}
    @app.get('/v1/admin/overview')
    def admin_overview(admin: Admin):
        with store.tx() as c: admin_check(c,admin,'overview_viewed','platform'); return a.overview(c)
    @app.get('/v1/admin/users')
    def admin_users(admin: Admin,search: Search=None,limit: Limit=50,offset: Offset=0):
        with store.tx() as c:
            admin_check(c,admin,'users_viewed','platform')
            return [dict(x) for x in c.execute('''SELECT u.id,u.eligible,EXISTS(SELECT 1 FROM collection_bindings b WHERE b.user_id=u.id) AS collection_bound FROM users u WHERE instr(lower(u.id),lower(?))>0 OR ?='' ORDER BY u.id LIMIT ? OFFSET ?''',(search or '',search or '',limit,offset))]
    @app.get('/v1/admin/users/{user_id}')
    def admin_user(user_id: Id,admin: Admin):
        with store.tx() as c: admin_check(c,admin,'user_viewed',user_id); return a.user_detail(c,store,user_id)
    @app.get('/v1/admin/users/{user_id}/transactions')
    def admin_transactions(user_id: Id,admin: Admin,kind: Kind|None=None,status: Status|None=None,cycle: Cycle=None,limit: Limit=50,offset: Offset=0):
        with store.tx() as c:
            admin_check(c,admin,'transactions_viewed',user_id); store._one(c,'SELECT id FROM users WHERE id=?',(user_id,)); return r.history(c,user_id,kind=kind,status=status,cycle=cycle,limit=limit,offset=offset)
    @app.get('/v1/admin/salary-receipts')
    def admin_receipts(admin: Admin,cycle: Cycle=None,limit: Limit=50,offset: Offset=0):
        with store.tx() as c:
            admin_check(c,admin,'salary_receipts_viewed','platform')
            return [dict(x) for x in c.execute('SELECT id,user_id,cycle,amount AS amount_minor FROM salary_receipts WHERE (? IS NULL OR cycle=?) ORDER BY cycle DESC,id LIMIT ? OFFSET ?',(cycle,cycle,limit,offset))]
    @app.get('/v1/admin/audit')
    def audit_log(admin: Admin,limit: Limit=50,offset: Offset=0):
        with store.tx() as c:
            admin_check(c,admin,'audit_viewed','platform'); return [dict(x) for x in c.execute('SELECT * FROM audit_log ORDER BY id DESC LIMIT ? OFFSET ?',(limit,offset))]
    @app.get('/v1/admin/dead-letters')
    def dead_letters(admin: Admin,limit: Limit=50,offset: Offset=0):
        with store.tx() as c:
            admin_check(c,admin,'dead_letters_viewed','platform'); return [dict(x) for x in c.execute('SELECT job_id,reason,created_at,resolved_at FROM dead_letters ORDER BY created_at DESC,job_id LIMIT ? OFFSET ?',(limit,offset))]
    @app.get('/v1/admin/runs/{run_id}')
    def admin_run(run_id: Id,admin: Admin):
        with store.tx() as c:
            admin_check(c,admin,'run_viewed',run_id)
            run=dict(store._one(c,'SELECT * FROM runs WHERE id=?',(run_id,)))
            run['allocations']=[dict(x) for x in c.execute('SELECT id,rule_id,destination_id,kind,priority,requested,available_before,status FROM allocations WHERE run_id=? ORDER BY position',(run_id,))]
            return run
