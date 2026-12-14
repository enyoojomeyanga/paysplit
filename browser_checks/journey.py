"""Real browser UI tests. No external provider or SMTP traffic."""
from playwright.sync_api import expect

def login(page,base,email,password):
    page.goto(base)
    page.get_by_label('Email address').fill(email)
    page.get_by_label('Password',exact=True).fill(password)
    page.get_by_role('button',name='Sign in',exact=True).click()

def nav(page,name):
    nav=page.get_by_role('navigation')
    target=nav.get_by_role('button',name=name,exact=True)
    if not target.is_visible():
        nav.locator('summary').click()
    target.click()
    expect(page.get_by_role('heading',name=name,level=1)).to_be_visible()

def test_registration_and_eligibility(page,workspace):
    base,store,auth,mail=workspace
    password='disposable test password'
    email='customer@example.com'
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto(base)
    page.get_by_role('button',name='Register',exact=True).click()
    page.get_by_label('First name').fill('Browser')
    page.get_by_label('Last name').fill('User')
    page.get_by_label('Email address').fill(email)
    page.get_by_label('Password',exact=True).fill(password)
    page.get_by_label('Confirm password').fill(password)
    page.get_by_role('button',name='Register',exact=True).click()
    expect(page.get_by_role('heading',name='Verify email',level=1)).to_be_visible()
    page.get_by_label('Email verification or reset code').fill(mail.codes[(email,'verify')])
    page.get_by_role('button',name='Verify email',exact=True).click()
    expect(page.get_by_role('heading',name='Sign in',level=1)).to_be_visible()
    login(page,base,email,password)
    expect(page.get_by_text('Verification required before financial actions.')).to_be_visible()
    nav(page,'Onboarding')
    page.get_by_label('Nigerian mobile number').fill('08012345678')
    page.get_by_role('button',name='Save profile').click()
    page.get_by_label('Identity method').select_option('NIN')
    page.get_by_role('button',name='Start verification').click()
    expect(page.get_by_role('link',name='Open hosted identity verification')).to_have_attribute('href','https://identity.dojah.io/verify/browser-fixture-code')
    nav(page,'Wallets')
    page.get_by_label('Name',exact=True).fill('Emergency reserve')
    page.get_by_label('Category').select_option('Emergency')
    page.get_by_label('Optional target (naira)').fill('1000.50')
    page.get_by_role('button',name='Save',exact=True).click()
    expect(page.get_by_role('heading',name='Emergency reserve',exact=True)).to_be_visible()
    nav(page,'Split rules')
    page.get_by_label('Value',exact=True).fill('50000')
    page.get_by_label('Priority (1–10)').fill('1')
    page.get_by_label('Rule state').select_option('true')
    page.get_by_role('button',name='Review rule').click()
    expect(page.locator('#notice')).to_contain_text('FINANCIAL ACTION BLOCKED')
    page.get_by_label('Rule state').select_option('false')
    page.get_by_role('button',name='Review rule').click()
    page.get_by_role('button',name='Confirm rule change').click()
    expect(page.get_by_role('cell',name='Inactive',exact=True)).to_be_visible()
    nav(page,'Overview')
    expect(page.get_by_text('Savings balance',exact=True)).to_be_visible()
    expect(page.get_by_role('heading',name='Salary partition')).to_be_visible()
    expect(page.get_by_role('heading',name='Salary allocation & split cash flow')).to_be_visible()
    for width in (320,375,768,1440):
        page.set_viewport_size({'width':width,'height':900})
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
        if width<=720:
            assert page.evaluate("getComputedStyle(document.querySelector('#nav')).position")=='fixed'
            assert page.get_by_role('navigation').get_by_role('button',name='Overview',exact=True).is_visible()
    assert page.evaluate('localStorage.length===0 && sessionStorage.length===0')
    page.reload()
    expect(page.get_by_role('heading',name='Sign in',level=1)).to_be_visible()
    assert not errors

def test_admin_role_and_settings(page,workspace):
    base,store,auth,mail=workspace
    password='disposable admin test password'
    email='admin@example.com'
    auth.provision_admin(email,'Admin','Tester',password)
    auth.verify(mail.codes[(email,'verify')],'fixture')
    login(page,base,email,password)
    expect(page.get_by_role('heading',name='Admin overview',level=1)).to_be_visible()
    assert page.get_by_role('navigation').get_by_role('button',name='Wallets',exact=True).count()==0
    nav(page,'Mail queue')
    expect(page.get_by_text('No records yet.')).to_be_visible()
    nav(page,'Settings')
    profile=page.get_by_role('heading',name='Administrator profile').locator('..')
    profile.get_by_label('First name').fill('Updated')
    profile.get_by_label('Nigerian mobile number').fill('08012345678')
    profile.get_by_label('Confirm current password').fill(password)
    profile.get_by_role('button',name='Save profile').click()
    expect(page.locator('#notice')).to_contain_text('Profile updated')
    page.get_by_role('button',name='Sign out').click()
    expect(page.get_by_role('heading',name='Sign in',level=1)).to_be_visible()


def test_manual_allocation_browser(page,funded_workspace):
    base,email,password,ledger,user=funded_workspace
    login(page,base,email,password)
    expect(page.get_by_text('Verification approved.')).to_be_visible()
    nav(page,'Run now')
    page.get_by_role('button',name='Preview allocation').click()
    expect(page.get_by_role('heading',name='Review before confirmation')).to_be_visible()
    page.get_by_role('button',name='Confirm this allocation').click()
    expect(page.get_by_role('heading',name='Transaction history')).to_be_visible()
    assert not ledger.verify()
