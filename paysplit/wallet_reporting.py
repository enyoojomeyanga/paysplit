"""Wallet-mode activity projection, distinct from immutable account statements.

An allocation is an instruction, not another salary receipt. Its current state
and net settled amount are shown separately from principal ever settled.
"""
from .domain import DomainError
from .reporting import as_pdf

ACTIVITY="""SELECT s.user_id,'salary' AS kind,s.id AS reference,s.cycle,
 s.gross AS requested_minor,s.net AS actual_minor,s.fee-s.organization_fee AS charged_fee_minor,
 'successful' AS status,NULL AS destination_id,NULL AS run_id,NULL AS rule_id,
 NULL AS priority,NULL AS method,NULL AS rule_value,
 'Salary received' AS description,'External salary funding' AS source,
 'Salary account' AS destination,s.reference AS provider_reference,
 s.paid_at AS provider_paid_at,j.recorded_at AS recorded_at,
 NULL AS fee_cap_minor,0 AS reversed_minor,NULL AS queue_reason
 FROM hp_credit s LEFT JOIN journal_clock j ON j.journal_id='hp-credit:'||s.id
 UNION ALL
 SELECT r.user_id,a.kind,a.id,r.cycle,a.requested,
 CASE WHEN a.status='successful' THEN a.requested ELSE 0 END,
 CASE WHEN a.status IN ('successful','reversed') THEN COALESCE(i.actual_fee,0) ELSE 0 END,
 a.status,a.destination_id,r.id,h.rule_id,h.priority,h.method,h.value,
 CASE WHEN a.kind='wallet' THEN 'Savings allocation' ELSE 'Beneficiary transfer' END,
 'Salary account',a.destination_id,i.reference,NULL,
 COALESCE(j.recorded_at,h.recorded_at),a.fee_cap,
 CASE WHEN a.status='reversed' THEN a.requested ELSE 0 END,q.reason
 FROM hp_allocation a JOIN hp_run r ON r.id=a.run_id
 LEFT JOIN hp_allocation_snapshot h ON h.allocation_id=a.id
 LEFT JOIN hp_intent i ON i.allocation_id=a.id
 LEFT JOIN hp_outbound q ON q.allocation_id=a.id
 LEFT JOIN journal_clock j ON j.journal_id=CASE
 WHEN a.kind='wallet' THEN 'hp-goal:'||a.id ELSE 'hp-reserve:'||a.id END"""

def history(c,user,*,kind=None,status=None,destination=None,search=None,start=None,end=None,reference=None,limit=50,offset=0):
    if start and end and start>end: raise DomainError('INVALID_PERIOD')
    if not 1<=limit<=100 or not 0<=offset<=100000: raise DomainError('INVALID_PAGINATION')
    sql='SELECT * FROM ('+ACTIVITY+') activity WHERE user_id=?'
    args=[user]
    for col,value in (('kind',kind),('status',status),('destination_id',destination),('reference',reference)):
        if value is not None:
            sql+=' AND '+col+'=?'; args.append(value)
    if start is not None:
        sql+=' AND recorded_at>=?'; args.append(start.isoformat())
    if end is not None:
        sql+=' AND substr(recorded_at,1,10)<=?'; args.append(end.isoformat())
    if search:
        sql+=" AND (instr(lower(reference),lower(?))>0 OR instr(lower(description),lower(?))>0 OR instr(lower(COALESCE(provider_reference,'')),lower(?))>0 OR instr(lower(COALESCE(destination_id,'')),lower(?))>0)"
        args.extend([search]*4)
    sql+=' ORDER BY CASE WHEN recorded_at IS NULL THEN 1 ELSE 0 END,recorded_at DESC,cycle DESC,kind,reference LIMIT ? OFFSET ?'
    rows=[dict(x) for x in c.execute(sql,(*args,limit,offset))]
    for row in rows:
        row.pop('user_id')
        row['date_basis']='UTC ledger recording or instruction creation; provider payment time separate'
        row['receipt_available']=row['status']=='successful'
        row['reason']=row['queue_reason'] or {'skipped_zero':'ZERO_ALLOCATION','skipped_insufficient':'INSUFFICIENT_FUNDS','skipped_fee_unapproved':'FEE_AUTHORIZATION_REQUIRED','failed':'PROVIDER_REPORTED_FAILURE','reversed':'PROVIDER_REPORTED_REVERSAL'}.get(row['status'])
        row.pop('queue_reason')
    return rows

def detail(c,user,kind,reference):
    rows=history(c,user,kind=kind,reference=reference,limit=1)
    if not rows: raise DomainError('NOT_FOUND')
    return rows[0]

def receipt(row):
    if not row['receipt_available']: raise DomainError('RECEIPT_NOT_AVAILABLE')
    return as_pdf('PaySplit transaction receipt',[
        'Sandbox record; not proof of a live bank payment.',
        'Reference: '+row['reference'],
        'Type: '+row['kind'],
        'Status: '+row['status'],
        'Requested amount (kobo): '+str(row['requested_minor']),
        'Actual amount (kobo): '+str(row['actual_minor']),
        'Customer fee (kobo): '+str(row['charged_fee_minor']),
        'Recorded at UTC: '+(row['recorded_at'] or 'Unknown'),
        'Provider payment time: '+(row['provider_paid_at'] or 'Not recorded'),
        'Source: '+row['source'],
        'Destination: '+row['destination'],
        'Provider reference: '+(row['provider_reference'] or 'Not applicable'),
        'Split execution: '+(row['run_id'] or 'Not applicable'),
        'Rule: '+(row['rule_id'] or 'Not recorded')])
