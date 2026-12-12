"""Read-only financial projections; no independently mutable balance columns."""
import csv
import io
from datetime import date
from .domain import DomainError


def history(c, user, *, kind=None, status=None, search=None, cycle=None, limit=50, offset=0):
    sql='SELECT type,reference,cycle,requested_minor,actual_minor,status,destination_id,run_id,recorded_at FROM reporting_activity WHERE user_id=?'
    args=[user]
    for column,value in [('type',kind),('status',status),('cycle',cycle)]:
        if value is not None:
            sql+=f' AND {column}=?'; args.append(value)
    if search:
        sql+=' AND (instr(lower(reference),lower(?))>0 OR instr(lower(COALESCE(destination_id,\'\')),lower(?))>0)'
        args.extend([search,search])
    return [dict(r) for r in c.execute(sql+' ORDER BY recorded_at DESC,cycle DESC,type,reference LIMIT ? OFFSET ?',(*args,limit,offset))]


def detail(c, store, user, kind, reference):
    return dict(store._one(c,'SELECT type,reference,cycle,requested_minor,actual_minor,status,destination_id,run_id,recorded_at FROM reporting_activity WHERE user_id=? AND type=? AND reference=?',(user,kind,reference)))


def summary(c, store, user):
    u=store._one(c,'SELECT eligible FROM users WHERE id=?',(user,))
    amounts={r['kind']:0 for r in c.execute('SELECT DISTINCT kind FROM accounts WHERE user_id=?',(user,))}
    for row in c.execute('SELECT id,kind FROM accounts WHERE user_id=?',(user,)):
        amounts[row['kind']]+=store._balance(c,row['id'])
    totals=c.execute("SELECT COALESCE(SUM(CASE WHEN type='salary' THEN actual_minor ELSE 0 END),0) AS received, COALESCE(SUM(CASE WHEN type='wallet_allocation' THEN actual_minor ELSE 0 END),0) AS wallet, COALESCE(SUM(CASE WHEN type='beneficiary_transfer' THEN actual_minor ELSE 0 END),0) AS paid FROM reporting_activity WHERE user_id=?",(user,)).fetchone()
    return {'currency':'NGN','period':'all_history','eligible':bool(u['eligible']),'salary_available_minor':amounts.get('salary',0),'reserved_minor':amounts.get('reserved',0),'wallet_balance_minor':amounts.get('wallet',0),'salary_received_minor':totals['received'],'wallet_allocated_minor':totals['wallet'],'beneficiary_settled_minor':totals['paid']}


def statement(c, user, *, start=None, end=None):
    """User liability accounts only. Dates are UTC recording dates, not bank settlement dates."""
    if start and end and start>end: raise DomainError('INVALID_PERIOD')
    rows=[dict(r) for r in c.execute('''SELECT e.id AS entry_id,e.journal_id,e.account_id,e.side,e.amount AS amount_minor,t.recorded_at
        FROM entries e JOIN journals j ON j.id=e.journal_id JOIN accounts a ON a.id=e.account_id
        LEFT JOIN journal_clock t ON t.journal_id=j.id WHERE a.user_id=? AND j.sealed=1 ORDER BY t.recorded_at,e.id''',(user,))]
    if (start or end) and any(r['recorded_at'] is None for r in rows): raise DomainError('LEGACY_DATES_UNAVAILABLE')
    opening={r['id']:0 for r in c.execute('SELECT id FROM accounts WHERE user_id=? ORDER BY id',(user,))}
    closing=opening.copy(); selected=[]
    for row in rows:
        day=date.fromisoformat(row['recorded_at'][:10]) if row['recorded_at'] else None
        delta=row['amount_minor'] if row['side']=='C' else -row['amount_minor']
        if start and day<start:
            opening[row['account_id']]+=delta; closing[row['account_id']]+=delta; continue
        if end and day>end: continue
        closing[row['account_id']]+=delta; selected.append({**row,'delta_minor':delta})
    return {'currency':'NGN','start':str(start) if start else None,'end':str(end) if end else None,'date_basis':'UTC local recording date','legacy_undated':sum(r['recorded_at'] is None for r in selected),'opening_minor':opening,'closing_minor':closing,'entries':selected}


def as_csv(report):
    out=io.StringIO(newline=''); w=csv.writer(out)
    # Prefix potentially spreadsheet-active text, even though current identifiers are restricted.
    def safe(x): return "'"+x if isinstance(x,str) and x.startswith(('=','+','-','@','\t','\r','\n')) else x
    w.writerow(['record_type','recorded_at_utc','journal_id','account_id','side','amount_minor_NGN','delta_minor_NGN','balance_minor_NGN'])
    for account,balance in report['opening_minor'].items(): w.writerow(['opening','','',safe(account),'','','',balance])
    for r in report['entries']: w.writerow(['entry',r['recorded_at'] or '',safe(r['journal_id']),safe(r['account_id']),r['side'],r['amount_minor'],r['delta_minor'],''])
    for account,balance in report['closing_minor'].items(): w.writerow(['closing','','',safe(account),'','','',balance])
    return out.getvalue()


def as_pdf(title, lines):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    out=io.BytesIO(); pdf=canvas.Canvas(out,pagesize=A4); pdf.setTitle(title)
    width,height=A4; page=0; y=0
    def header():
        nonlocal page,y
        page+=1; pdf.setFillColorRGB(.10,.17,.23); pdf.setFont('Helvetica-Bold',17); pdf.drawString(42,height-48,title)
        pdf.setFont('Helvetica',9); pdf.drawString(42,height-66,'PaySplit | LOCAL TEST DATA ONLY | NGN'); pdf.drawRightString(width-42,24,f'Page {page}'); y=height-94
    header()
    for line in lines:
        # Long identifiers can contain no spaces, so use a bounded monospace wrap.
        import textwrap
        for part in textwrap.wrap(str(line),width=83,replace_whitespace=True) or ['']:
            if y<50: pdf.showPage(); header()
            pdf.setFont('Courier',9); pdf.drawString(42,y,part); y-=14
    pdf.save(); return out.getvalue()


def statement_pdf(report):
    lines=[f"Period: {report['start'] or 'all history'} to {report['end'] or 'latest'}",'Dates: UTC local recording date; unknown legacy dates are marked.',f"Undated entries: {report['legacy_undated']}",'Amounts are integer kobo. Credits increase user liability balances.','', 'OPENING BALANCES']
    lines += [f'{a}: {v}' for a,v in report['opening_minor'].items()]
    lines += ['', 'POSTED ENTRIES']
    for r in report['entries']:
        lines += [f"{r['recorded_at'] or 'undated'} | {r['journal_id']}",f"  {r['account_id']} | {r['side']} | {r['amount_minor']} kobo"]
    lines += ['', 'CLOSING BALANCES']+[f'{a}: {v}' for a,v in report['closing_minor'].items()]
    return as_pdf('Account statement',lines)


def receipt_pdf(row):
    if row['status']!='successful': raise DomainError('RECEIPT_NOT_AVAILABLE')
    return as_pdf('Transaction receipt',[f"Reference: {row['reference']}",f"Type: {row['type']}",f"Status: {row['status']}",f"Amount: {row['actual_minor']} kobo (NGN)",f"Activity created: {row['recorded_at'] or 'unknown (legacy)'}",f"Destination: {row['destination_id'] or 'salary account'}",f"Split: {row['run_id'] or 'not applicable'}"])
