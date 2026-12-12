"""Disposable local demonstration. No real money or personal data."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from .store import Store

def main():
    with TemporaryDirectory() as d:
        s=Store(Path(d)/'demo.db'); s.fixture_user('demo',True)
        for name,kind,method,value,priority in [('tithe','beneficiary','percentage',1000,1),('mother','beneficiary','fixed',10000000,2),('savings','wallet','fixed',20000000,3),('brother','beneficiary','fixed',5000000,4)]:
            s.add_destination('demo',name,kind); s.save_rule('demo','r-'+name,name,method,value,priority,True)
        s.fixture_confirm_salary('demo','demo_salary','2026-12',30000000)
        run=s.start_run('demo','demo_salary','automatic')
        # Explicit local fixtures, never payment provider evidence.
        i=0
        while True:
            p=s.report('demo',run)
            pending=next((a for a in p['allocations'] if a['status']=='pending'),None)
            if not pending: break
            i+=1
            s.fixture_outcome(pending['id'],f'demo_event_{i}','settled',f'demo_provider_{i}')
        p=s.report('demo',run)
        print('LOCAL FIXTURE ONLY — no provider contacted')
        print(json.dumps({'status':p['status'],'allocations':[{'rule':a['rule_id'],'requested_kobo':a['requested'],'status':a['status']} for a in p['allocations']],'balances_kobo':p['balances'],'internal_invariant_issues':s.verify()},indent=2))

if __name__=='__main__': main()
