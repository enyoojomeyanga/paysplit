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
    page.get_by_role('link',name='Create an account',exact=True).click()
    expect(page.get_by_role('heading',name='Create your account',level=1)).to_be_visible()
    page.get_by_label('First name').fill('Browser')
    page.get_by_label('Last name').fill('User')
    page.get_by_label('Email address').fill(email)
    page.get_by_label('Password',exact=True).fill(password)
    page.get_by_label('Confirm password').fill(password)
    page.get_by_role('button',name='Create account',exact=True).click()
    expect(page.get_by_role('heading',name='Verify your email',level=1)).to_be_visible()
    page.get_by_label('Email verification code').fill(mail.codes[(email,'verify')])
    page.get_by_role('button',name='Verify email',exact=True).click()
    expect(page.get_by_role('heading',name='Email verified',level=1)).to_be_visible()
    page.get_by_role('button',name='Continue to sign in').click()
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
    page.get_by_role('button',name='Save and create rule').click()
    expect(page.get_by_role('heading',name='Split rules',level=1)).to_be_visible()
    expect(page.get_by_label('Destination',exact=True).locator('option:checked')).to_have_text('Emergency reserve · wallet')
    page.get_by_label('Rule name').fill('Emergency rule')
    page.get_by_label('Amount (₦) or percentage (%)',exact=True).fill('500')
    page.get_by_label('Priority (1–10)').fill('1')
    page.get_by_label('Rule state').select_option('true')
    page.get_by_role('button',name='Review rule').click()
    expect(page.locator('#notice')).to_contain_text('FINANCIAL ACTION BLOCKED')
    page.get_by_label('Rule state').select_option('false')
    page.get_by_label('Amount (₦) or percentage (%)',exact=True).fill('500.123')
    page.get_by_role('button',name='Review rule').click()
    expect(page.locator('#notice')).to_contain_text('at most two decimal places')
    page.get_by_label('Amount (₦) or percentage (%)',exact=True).fill('500.25')
    page.get_by_role('button',name='Review rule').click()
    page.get_by_role('button',name='Confirm rule change').click()
    expect(page.get_by_role('cell',name='Inactive',exact=True)).to_be_visible()
    expect(page.get_by_role('cell',name='Emergency rule',exact=True)).to_be_visible()
    expect(page.get_by_role('cell',name='₦500.25',exact=True)).to_be_visible()
    page.get_by_role('button',name='Edit',exact=True).click()
    expect(page.get_by_label('Rule name')).to_have_value('Emergency rule')
    expect(page.get_by_label('Amount (₦) or percentage (%)',exact=True)).to_have_value('500.25')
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

def test_auth_navigation_and_password_recovery(page,workspace):
    base,store,auth,mail=workspace
    email='recovery@example.com'; old='disposable old password'; new='disposable new password'
    auth.register(email,'Recovery','Tester',old,old,'fixture')
    auth.verify(mail.codes[(email,'verify')],'fixture')
    page.goto(base)
    expect(page.get_by_role('heading',name='Sign in',level=1)).to_be_visible()
    expect(page.locator('#view form')).to_have_count(1)
    assert page.get_by_label('Email verification code').count()==0
    assert page.get_by_label('Password reset code').count()==0
    assert page.get_by_role('link',name='Resend verification code').count()==0
    assert page.get_by_role('link',name='Reset password',exact=True).count()==0
    page.get_by_label('Password',exact=True).fill(old)
    page.get_by_role('button',name='Show password',exact=True).click()
    expect(page.get_by_label('Password',exact=True)).to_have_attribute('type','text')
    page.get_by_role('button',name='Hide password',exact=True).click()
    expect(page.get_by_label('Password',exact=True)).to_have_attribute('type','password')
    page.get_by_role('link',name='Create an account').click()
    expect(page).to_have_url(base+'/#create-account')
    page.go_back()
    expect(page.get_by_role('heading',name='Sign in',level=1)).to_be_visible()
    page.go_forward()
    expect(page.get_by_role('heading',name='Create your account',level=1)).to_be_visible()
    page.reload()
    expect(page.get_by_role('heading',name='Create your account',level=1)).to_be_visible()
    page.get_by_role('link',name='Sign in',exact=True).click()
    page.get_by_role('link',name='Forgot password?').click()
    expect(page.get_by_role('heading',name='Forgot password?',level=1)).to_be_visible()
    expect(page.locator('#view form input')).to_have_count(1)
    page.get_by_label('Email address').fill(email)
    page.get_by_role('button',name='Send reset code').click()
    expect(page.get_by_role('heading',name='Reset your password',level=1)).to_be_visible()
    expect(page.locator('#notice')).to_contain_text('If the account is eligible')
    for width in (320,390,768,1440):
        page.set_viewport_size({'width':width,'height':844})
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
        expect(page.get_by_role('button',name='Reset password',exact=True)).to_be_visible()
    page.get_by_label('Password reset code').fill(mail.codes[(email,'reset')])
    page.get_by_label('New password',exact=True).fill(new)
    page.get_by_label('Confirm password').fill('different password')
    page.get_by_role('button',name='Reset password',exact=True).click()
    expect(page.locator('#notice')).to_contain_text('The passwords do not match')
    page.get_by_label('Confirm password').fill(new)
    page.get_by_role('button',name='Reset password',exact=True).click()
    expect(page.get_by_role('heading',name='Password reset',level=1)).to_be_visible()
    page.get_by_role('button',name='Continue to sign in').click()
    page.get_by_label('Email address').fill(email)
    page.get_by_label('Password',exact=True).fill(old)
    page.get_by_role('button',name='Sign in',exact=True).click()
    expect(page.locator('#notice')).to_contain_text('The email address or password is incorrect')
    page.get_by_label('Password',exact=True).fill(new)
    page.get_by_role('button',name='Sign in',exact=True).click()
    expect(page.get_by_text('Verification required before financial actions.')).to_be_visible()
    assert page.evaluate('localStorage.length===0 && sessionStorage.length===0')

def test_unverified_sign_in_recovers_via_contextual_resend(page,workspace):
    base,store,auth,mail=workspace
    email='unverified@example.com'; password='disposable verify password'
    auth.register(email,'Unverified','User',password,password,'fixture')
    old=mail.codes[(email,'verify')]
    login(page,base,email,password)
    expect(page.get_by_role('heading',name='Verify your email',level=1)).to_be_visible()
    page.get_by_role('link',name='Resend verification code').click()
    expect(page.get_by_role('heading',name='Resend verification code',level=1)).to_be_visible()
    expect(page.get_by_label('Email address')).to_have_value(email)
    page.get_by_role('button',name='Send verification code').click()
    expect(page.get_by_role('heading',name='Verify your email',level=1)).to_be_visible()
    assert old!=mail.codes[(email,'verify')]
    page.get_by_label('Email verification code').fill(old)
    page.get_by_role('button',name='Verify email',exact=True).click()
    expect(page.locator('#notice')).to_contain_text('This code is invalid or expired')
    page.get_by_label('Email verification code').fill(mail.codes[(email,'verify')])
    page.get_by_role('button',name='Verify email',exact=True).click()
    expect(page.get_by_role('heading',name='Email verified',level=1)).to_be_visible()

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


def test_manual_allocation_browser(page,funded_workspace,workspace):
    base,email,password,ledger,user=funded_workspace
    login(page,base,email,password)
    expect(page.get_by_text('Verification approved.')).to_be_visible()
    nav(page,'Run now')
    page.get_by_role('button',name='Preview allocation').click()
    expect(page.get_by_role('heading',name='Review before confirmation')).to_be_visible()
    page.get_by_role('button',name='Confirm this allocation').click()
    expect(page.get_by_role('heading',name='Transaction history')).to_be_visible()
    assert not ledger.verify()
    page.get_by_role('button',name='Sign out').click()
    _,store,auth,mail=workspace
    admin_email='execution-admin@example.com'
    auth.provision_admin(admin_email,'Execution','Admin',password)
    auth.verify(mail.codes[(admin_email,'verify')],'fixture')
    login(page,base,admin_email,password)
    page.get_by_label('Search name, email or user reference').fill('Funded Tester')
    page.get_by_role('button',name='Search',exact=True).click()
    page.get_by_role('button',name='Funded Tester',exact=True).click()
    expect(page.get_by_role('heading',name='Recent activity')).to_be_visible()
    page.get_by_role('button',name='Inspect',exact=True).first.click()
    expect(page.get_by_role('heading',name='Execution successful')).to_be_visible()
    assert not ledger.verify()
