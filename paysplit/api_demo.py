"""Start a fresh, private loopback demo; never use real credentials or data."""
from tempfile import TemporaryDirectory
from pathlib import Path
from secrets import token_urlsafe
import uvicorn
from .store import Store
from .api import create_app

def main():
    with TemporaryDirectory(prefix='paysplit-demo-') as directory:
        store=Store(Path(directory)/'demo.db')
        store.fixture_user('demo-user',True)
        store.fixture_confirm_salary('demo-user','demo-salary','2026-12',60_000_000)
        store.add_destination('demo-user','demo-wallet','wallet')
        store.save_rule('demo-user','demo-rule','demo-wallet','fixed',20_000_000,1,True)
        token=token_urlsafe(32)
        print('LOCAL DEMO ONLY — temporary test data, no real integrations.',flush=True)
        print('Open http://127.0.0.1:8000/docs, select Authorize, and enter this temporary token:',flush=True)
        print(token,flush=True)
        print('Never publish the port or share the token. Database is deleted on exit.',flush=True)
        uvicorn.run(create_app(store,{token:'demo-user'}),host='127.0.0.1',port=8000)

if __name__=='__main__': main()
