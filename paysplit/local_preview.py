"""Private local UI preview using disposable synthetic test fixtures.

Never deploy this launcher or expose its port. No external provider is contacted.
No real credential or identity data is required. Ctrl+C deletes its database.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import runpy
import time
import webbrowser

def main():
    root=Path(__file__).resolve().parent.parent
    fixtures=runpy.run_path(str(root/'browser_checks'/'conftest.py'))
    with TemporaryDirectory(prefix='paysplit-preview-') as directory:
        server=fixtures['workspace'].__wrapped__(Path(directory))
        try:
            workspace=next(server)
            base,email,password,ledger,user=fixtures['funded_workspace'].__wrapped__(workspace)
            _,store,auth,mail=workspace
            admin_email='admin@example.com'
            admin_password='disposable admin test password'
            auth.provision_admin(admin_email,'Admin','Tester',admin_password)
            auth.verify(mail.codes[(admin_email,'verify')],'fixture')
            print('LOCAL PREVIEW ONLY - synthetic provider and email fixtures')
            print('Open:',base)
            print('Customer:',email)
            print('Password:',password)
            print('Administrator:',admin_email)
            print('Password:',admin_password)
            print('Gross synthetic salary: NGN 2,500.00; net: NGN 2,462.50')
            print('Do not enter real identity information or expose the port. Ctrl+C exits.')
            try:
                webbrowser.open(base)
                while True: time.sleep(1)
            except KeyboardInterrupt:
                pass
        finally:
            server.close()

if __name__=='__main__':
    main()
