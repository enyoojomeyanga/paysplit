"""Read-only comparison with independently supplied normalized statement records.
No statement fetching, real-provider trust establishment, or automatic adjustments.
"""
from dataclasses import dataclass
from typing import Literal
from .domain import minor
from .store import Store

@dataclass(frozen=True)
class StatementRecord:
    kind: Literal['salary','payout']
    reference: str
    account_reference: str
    amount_minor: int
    currency: str
    status: str
    key: str | None = None

    def validate(self):
        Store._identifier(self.reference); Store._identifier(self.account_reference)
        minor(self.amount_minor)
        if self.currency!='NGN': raise ValueError('UNSUPPORTED_CURRENCY')
        if self.kind=='salary' and self.status=='confirmed' and self.key is None: return
        if self.kind=='payout' and self.status in ('pending','settled','failed'):
            Store._identifier(self.key); return
        raise ValueError('INVALID_STATEMENT_RECORD')

@dataclass(frozen=True)
class Statement:
    records: tuple[StatementRecord,...]
    complete: bool  # caller asserts full-history coverage; not independently established


def reconcile(store: Store, statement: Statement):
    if type(statement.complete) is not bool: raise ValueError('INVALID_COVERAGE_FLAG')
    issues=[]; external={}; refs=set()
    for record in statement.records:
        record.validate()
        key=(record.kind,record.reference if record.kind=='salary' else record.key)
        ref=(record.kind,record.reference)
        if key in external or ref in refs:
            issues.append(('DUPLICATE_EXTERNAL_RECORD',record.reference)); continue
        external[key]=record; refs.add(ref)
    with store.connect() as c:
        c.execute('BEGIN')
        local={}
        for r in c.execute('SELECT p.reference,p.collection_reference,s.amount FROM provider_receipts p JOIN salary_receipts s ON s.id=p.receipt_id'):
            local[('salary',r['reference'])]=(r['reference'],r['collection_reference'],r['amount'],'confirmed')
        for r in c.execute('''SELECT p.*,a.requested,b.reference AS recipient FROM payout_jobs p JOIN allocations a ON a.id=p.id
            JOIN recipient_bindings b ON b.destination_id=a.destination_id WHERE EXISTS(SELECT 1 FROM dispatch_attempts t WHERE t.job_id=p.id AND t.mode='dispatch')'''):
            local[('payout',r['idempotency_key'])]=(r['provider_ref'],r['recipient'],r['requested'],r['status'])
        untracked=c.execute('SELECT COUNT(*) FROM salary_receipts s WHERE NOT EXISTS(SELECT 1 FROM provider_receipts p WHERE p.receipt_id=s.id)').fetchone()[0]
        untracked+=c.execute('''SELECT COUNT(*) FROM payout_jobs p JOIN allocations a ON a.id=p.id WHERE NOT EXISTS(SELECT 1 FROM recipient_bindings b WHERE b.destination_id=a.destination_id)''').fetchone()[0]
        undispatched=c.execute("""SELECT COUNT(*) FROM payout_jobs p JOIN allocations a ON a.id=p.id JOIN recipient_bindings b ON b.destination_id=a.destination_id
            WHERE NOT EXISTS(SELECT 1 FROM dispatch_attempts t WHERE t.job_id=p.id AND t.mode='dispatch')""").fetchone()[0]
    matched=0; pending=undispatched
    for key,(reference,account,amount,status) in local.items():
        r=external.pop(key,None)
        if r is None:
            if statement.complete: issues.append(('MISSING_EXTERNAL',key[1]))
            continue
        if (reference and reference!=r.reference) or account!=r.account_reference or amount!=r.amount_minor:
            issues.append(('DETAIL_MISMATCH',key[1])); continue
        if status in ('pending','unknown') and r.status=='pending': pending+=1; continue
        if status!=r.status: issues.append(('STATUS_MISMATCH',key[1])); continue
        matched+=1
    for key in external: issues.append(('MISSING_INTERNAL',key[1]))
    # Internal check is a separate snapshot; concurrent activity can produce timing differences.
    internal=store.verify()
    return {'status':'attention_required' if issues or internal else 'incomplete' if not statement.complete or untracked or pending else 'matched',
            'matched':matched,'pending':pending,'untracked_local_records':untracked,'coverage_complete_claimed':statement.complete,
            'issues':[{'code':code,'reference':ref} for code,ref in issues],'internal_issues':internal}
