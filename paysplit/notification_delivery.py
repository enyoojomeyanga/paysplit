"""Durable notification delivery, separate from financial execution.

SMTP cannot guarantee exactly-once delivery. Claim before sending; an ambiguous
failure or crash remains under review, never automatically sends a second copy.
"""
from datetime import datetime,timezone,timedelta
from time import time
from uuid import uuid4
import hashlib

DDL="""CREATE TABLE IF NOT EXISTS hp_mail_queue(
 user_id TEXT NOT NULL REFERENCES users(id), event TEXT NOT NULL, reference TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('ready','sending','sent','review','suppressed')),
 lease_token TEXT, lease_until BIGINT, sent_at BIGINT, reason TEXT,
 PRIMARY KEY(user_id,event,reference))"""

EVENTS={
 'split_successful':('Salary split completed','All allocations in your salary split succeeded.'),
 'split_partial':('Salary split partly completed','Some allocations did not complete. Sign in to review them.'),
 'split_failed':('Salary split not completed','No allocation is currently successful. Sign in to review the result.'),
 'split_insufficient_funds':('Insufficient funds for a rule','At least one rule was skipped because funds were insufficient.'),
 'kyc_approved':('Identity verification approved','Your identity verification has been approved.'),
 'kyc_rejected':('Identity verification result','Your identity verification was not approved. Sign in for next steps.'),
 'kyc_action_required':('Identity verification action required','Sign in to complete the required verification steps.'),
 'salary_received':('Salary received','A salary credit has been confirmed.'),
 'hp_payout_successful':('Beneficiary payment recorded','A beneficiary payment has been recorded as successful.'),
 'hp_payout_failed':('Beneficiary payment failed','A beneficiary transfer failed. Sign in to review the result.'),
 'hp_payout_reversed':('Beneficiary payment reversed','A beneficiary transfer was reversed. Sign in to review the result.'),
}

def _naira(kobo):
    sign='-' if kobo<0 else ''
    kobo=abs(kobo)
    return f'NGN {sign}{kobo//100:,}.{kobo%100:02d}'

class NotificationDelivery:
    def __init__(self,store,mailer,*,clock=time):
        self.store,self.mailer,self.clock=store,mailer,clock

    def migrate(self):
        with self.store.tx() as c: c.execute(DDL)

    def enqueue(self):
        with self.store.tx() as c:
            for event in EVENTS:
                c.execute("""INSERT OR IGNORE INTO hp_mail_queue(user_id,event,reference,state)
                    SELECT n.user_id,n.event,n.reference,'ready' FROM notifications n
                    JOIN auth_identities i ON i.id=n.user_id WHERE n.event=?
                    AND i.role='customer' AND i.active=1 AND i.verified_at IS NOT NULL""",(event,))

    def monthly(self):
        """Previous completed WAT salary cycle; optional snapshot, not a statement."""
        today=datetime.fromtimestamp(self.clock(),timezone(timedelta(hours=1))).date()
        cycle=(today.replace(day=1)-timedelta(days=1)).strftime('%Y-%m')
        with self.store.tx() as c:
            c.execute("""INSERT OR IGNORE INTO hp_mail_queue(user_id,event,reference,state)
              SELECT DISTINCT r.user_id,'monthly_summary',r.cycle,'ready' FROM hp_run r
              JOIN auth_identities i ON i.id=r.user_id
              WHERE r.cycle=? AND i.active=1 AND i.verified_at IS NOT NULL""",(cycle,))

    def claim(self):
        now=int(self.clock())
        with self.store.tx() as c:
            c.execute("""UPDATE hp_mail_queue SET state='review',reason='DELIVERY_UNKNOWN',
                lease_token=NULL,lease_until=NULL WHERE state='sending' AND lease_until<=?""",(now,))
            row=c.execute("""SELECT q.*,i.email,i.active,i.verified_at
                FROM hp_mail_queue q JOIN auth_identities i ON i.id=q.user_id
                WHERE q.state='ready' ORDER BY q.user_id,q.event,q.reference LIMIT 1""").fetchone()
            if not row: return None
            key=(row['user_id'],row['event'],row['reference'])
            token=uuid4().hex
            if not row['active'] or row['verified_at'] is None:
                c.execute("UPDATE hp_mail_queue SET state='suppressed',reason='ACCOUNT_INACTIVE' WHERE user_id=? AND event=? AND reference=?",key)
                return ()
            if row['event']=='monthly_summary':
                pref=c.execute('SELECT optional_reminders FROM hp_preferences WHERE user_id=?',(row['user_id'],)).fetchone()
                if pref and not pref[0]:
                    c.execute("UPDATE hp_mail_queue SET state='suppressed',reason='OPTIONAL_DISABLED' WHERE user_id=? AND event=? AND reference=?",key)
                    return ()
                subject='Monthly split summary'
                gross=c.execute('SELECT COALESCE(SUM(gross),0) FROM hp_credit WHERE user_id=? AND cycle=?',(row['user_id'],row['reference'])).fetchone()[0]
                totals=c.execute("""SELECT COALESCE(SUM(CASE WHEN a.kind='wallet' AND a.status='successful' THEN a.requested ELSE 0 END),0),
                  COALESCE(SUM(CASE WHEN a.kind='beneficiary' AND a.status='successful' THEN a.requested ELSE 0 END),0)
                  FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id WHERE r.user_id=? AND r.cycle=?""",(row['user_id'],row['reference'])).fetchone()
                body=f"Salary cycle {row['reference']}. Confirmed gross salary: {_naira(gross)}. Current successful savings allocations: {_naira(totals[0])}. Current successful beneficiary payments: {_naira(totals[1])}. Sign in for the current statement."
            else:
                subject,body=EVENTS[row['event']]
                if row['event'].startswith('split_'):
                    from .hepaid_ledger import run_status
                    statuses=[a['status'] for a in c.execute(
                        'SELECT a.status FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id WHERE r.id=? AND r.user_id=?',
                        (row['reference'],row['user_id']))]
                    state=run_status(statuses)
                    expected={'split_successful':'successful','split_partial':'partially_completed','split_failed':'failed'}
                    matches=bool(statuses) and (state==expected[row['event']] if row['event'] in expected
                        else state!='pending' and 'skipped_insufficient' in statuses)
                    if not matches:
                        c.execute("UPDATE hp_mail_queue SET state='suppressed',reason='SPLIT_RESULT_CHANGED' WHERE user_id=? AND event=? AND reference=?",key)
                        return ()
                elif row['event']=='hp_payout_successful':
                    allocation=c.execute("""SELECT a.status,a.requested,i.actual_fee FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id
                      LEFT JOIN hp_intent i ON i.allocation_id=a.id WHERE a.id=? AND r.user_id=?""",(row['reference'],row['user_id'])).fetchone()
                    if not allocation or allocation['status']!='successful':
                        c.execute("UPDATE hp_mail_queue SET state='suppressed',reason='NO_CURRENT_SUCCESS' WHERE user_id=? AND event=? AND reference=?",key)
                        return ()
                    body+=f" Amount: {_naira(allocation['requested'])}. Fee: {_naira(allocation['actual_fee'] or 0)}. Receipt reference: {row['reference']}. Download the receipt after signing in."
                elif row['event']=='salary_received':
                    credit=c.execute('SELECT gross,net,fee-organization_fee AS charged FROM hp_credit WHERE id=? AND user_id=?',(row['reference'],row['user_id'])).fetchone()
                    if not credit:
                        c.execute("UPDATE hp_mail_queue SET state='review',reason='RECEIPT_MISSING' WHERE user_id=? AND event=? AND reference=?",key)
                        return ()
                    body+=f" Gross: {_naira(credit['gross'])}. Net: {_naira(credit['net'])}. Customer fee: {_naira(credit['charged'])}."
            c.execute("UPDATE hp_mail_queue SET state='sending',lease_token=?,lease_until=? WHERE user_id=? AND event=? AND reference=?",(token,now+120,*key))
            msgid='<'+hashlib.sha256(repr(key).encode()).hexdigest()+'@paysplit.invalid>'
            return key,token,row['email'],subject,'PaySplit sandbox notice. No real money. '+body,msgid

    def work_once(self):
        claim=self.claim()
        if claim is None: return False
        if not claim: return True
        key,token,email,subject,body,msgid=claim
        try:
            self.mailer.send_notice(email,subject,body,msgid)
            state,reason='sent',None
        except Exception:
            state,reason='review','DELIVERY_UNKNOWN'
        with self.store.tx() as c:
            c.execute("""UPDATE hp_mail_queue SET state=?,reason=?,sent_at=?,lease_token=NULL,lease_until=NULL
                WHERE user_id=? AND event=? AND reference=? AND state='sending' AND lease_token=?""",
                (state,reason,int(self.clock()) if state=='sent' else None,*key,token))
        return True

def main():
    import argparse,os
    from .postgres import PostgresStore
    from .mailer import SMTPMailer
    p=argparse.ArgumentParser(description='Deliver sandbox financial notices')
    p.add_argument('--sandbox-notices',action='store_true',required=True)
    p.add_argument('--limit',type=int,default=20)
    a=p.parse_args()
    if not 1<=a.limit<=100 or os.environ.get('PAYSPLIT_AUTH_MODE')!='smtp' or os.environ.get('PAYSPLIT_WALLET_SANDBOX')!='1':
        p.error('Explicit sandbox configuration required')
    try:
        store=PostgresStore(os.environ['DATABASE_URL'],os.environ.get('PAYSPLIT_DB_SCHEMA','paysplit'))
        if store.health()!=1: raise RuntimeError()
        worker=NotificationDelivery(store,SMTPMailer.from_env())
        worker.migrate();worker.enqueue();worker.monthly()
        count=0
        while count<a.limit and worker.work_once(): count+=1
        print('Notice records processed:',count)
    except Exception:
        p.exit(1,'Notice worker unavailable; inspect configuration privately.\n')

if __name__=='__main__':
    main()
