"""Disposable reporting demonstration; all monetary effects are synthetic."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
from secrets import token_urlsafe
from .store import Store
from .api import create_app
from .administration import provision_admin


def main():
    with TemporaryDirectory() as tmp:
        s=Store(Path(tmp)/'report.db'); s.fixture_user('demo-user',True); provision_admin(s,'operator')
        s.fixture_confirm_salary('demo-user','demo-salary','2026-12',60_000_000)
        s.add_destination('demo-user','demo-wallet','wallet'); s.save_rule('demo-user','wallet-rule','demo-wallet','fixed',20_000_000,1,True)
        s.add_destination('demo-user','demo-recipient','beneficiary'); s.save_rule('demo-user','recipient-rule','demo-recipient','fixed',10_000_000,2,True)
        run=s.start_run('demo-user','demo-salary','automatic')
        job=s.report('demo-user',run)['allocations'][1]['id']
        s.fixture_outcome(job,'demo-outcome','settled','demo-provider-ref')
        customer,admin=token_urlsafe(32),token_urlsafe(32)
        with TestClient(create_app(s,{customer:'demo-user'},admin_tokens={admin:'operator'})) as c:
            h={'Authorization':'Bearer '+customer}; ah={'Authorization':'Bearer '+admin}
            def get(path,headers=h):
                resp=c.get(path,headers=headers); resp.raise_for_status(); return resp
            result={'summary':get('/v1/me/summary').json(),'admin':get('/v1/admin/overview',ah).json(),
                    'notifications':[x['event'] for x in get('/v1/notifications').json()],
                    'statement_closing_minor':get('/v1/statements/json').json()['closing_minor'],
                    'csv_bytes':len(get('/v1/statements/csv').content),'pdf_bytes':len(get('/v1/statements/pdf').content),
                    'internal_issues':s.verify()}
            assert result['statement_closing_minor']==get('/v1/me/balances').json()['balances_minor']
            assert not result['internal_issues']; assert c.get('/v1/admin/overview',headers=h).status_code==403
            print(json.dumps(result,indent=2))

if __name__=='__main__': main()
