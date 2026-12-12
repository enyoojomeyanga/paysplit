"""Explicit local fixture runner. No network provider and no public control endpoint."""
import argparse
import json
from pathlib import Path
from time import sleep
from .automation import Automation, LocalFixtureProvider
from .store import Store

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local-fixture',action='store_true',required=True)
    parser.add_argument('--db',type=Path,required=True)
    parser.add_argument('command',choices=['seed','tick','loop','status'])
    args=parser.parse_args()
    if args.command=='seed':
        if args.db.exists(): parser.error('seed requires a new disposable database path')
        # Exclusive creation prevents accidentally seeding an existing DB.
        args.db.touch(exist_ok=False)
    elif not args.db.is_file(): parser.error('seed a new disposable fixture database first')
    s=Store(args.db); a=Automation(s)
    if args.command=='seed':
        s.fixture_user('demo-user',True)
        for name,kind,method,value,priority in [('tithe','beneficiary','percentage',1000,1),('mother','beneficiary','fixed',10_000_000,2),('savings','wallet','fixed',20_000_000,3),('brother','beneficiary','fixed',5_000_000,4)]:
            s.add_destination('demo-user',name,kind); s.save_rule('demo-user','r-'+name,name,method,value,priority,True)
        s.fixture_confirm_salary('demo-user','demo-salary','2026-12',30_000_000)
        print('LOCAL FIXTURE: seeded confirmed synthetic salary, no real money')
    elif args.command=='status':
        with s.connect() as c:
            runs=[(r['user_id'],r['id']) for r in c.execute('SELECT user_id,id FROM runs ORDER BY rowid')]
            counts={r['state']:r['n'] for r in c.execute('SELECT state,count(*) AS n FROM dispatch_queue GROUP BY state')}
        reports=[s.report(user,rid) for user,rid in runs]
        print(json.dumps({'environment':'LOCAL FIXTURE ONLY','queue':counts,'runs':[{'status':r['status'],'trigger':r['trigger'],'balances_minor':r['balances'],'allocation_statuses':[x['status'] for x in r['allocations']]} for r in reports], 'invariant_issues':a.verify()},indent=2))
    else:
        p=LocalFixtureProvider(s)
        def tick():
            runs=a.schedule(); processed=0
            for _ in range(100):
                if not a.work_once(p): break
                processed+=1
            print(json.dumps({'environment':'LOCAL FIXTURE ONLY','scheduled_runs':len(runs),'worker_actions':processed,'invariant_issues':a.verify()}),flush=True)
        if args.command=='tick': tick()
        else:
            try:
                while True: tick(); sleep(2)
            except KeyboardInterrupt: pass

if __name__=='__main__': main()
