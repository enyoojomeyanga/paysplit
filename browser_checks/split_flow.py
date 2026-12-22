"""Offline UI regression checks. Run with python browser_checks/split_flow.py."""
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect

WEB = Path(__file__).resolve().parents[1] / 'web'
RUN = {'id': 'r1', 'cycle': '2026-12', 'gross': 120000, 'net': 115000, 'status': 'pending',
       'allocations': [
           dict(destination_id='a', kind='wallet', requested=50000, status='successful', priority=1),
           dict(destination_id='b', kind='beneficiary', requested=30000, status='reserved', priority=2),
           dict(destination_id='c', kind='wallet', requested=90000, status='skipped_insufficient', priority=3)]}


def check(browser, width):
    page = browser.new_page(viewport={'width': width, 'height': 850})
    page.set_default_timeout(3500)
    errors, sent = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    data = {
        '/rules': [], '/destinations': [], '/wallet-ledger/automation': {'enabled': False},
        '/wallet-ledger/preferences': {'next_expected_split_date': '2026-12-31'},
        '/wallet-ledger/destinations': [], '/wallet-ledger/runs': [RUN],
        '/wallet-ledger/runs/r1': RUN,
        '/wallet-ledger/receipts': [dict(id=i, cycle=i, gross_minor=120000) for i in ['a', 'b']],
        '/wallet-ledger/preview': dict(revision='rev', gross_minor=120000, available_minor=115000,
                                       remaining_minor=65000, rows=[]),
    }

    def respond(route):
        req = route.request
        path = urlsplit(req.url).path
        if path == '/':
            return route.fulfill(path=WEB / 'index.html')
        if path == '/web-assets/app.js':
            # Mount the authenticated view in this isolated browser fixture.
            js = (WEB / 'app.js').read_text(encoding='utf-8')
            js += "\nidentity={role:'customer'};show('Run now');"
            return route.fulfill(body=js, content_type='application/javascript')
        if path == '/web-assets/styles.css':
            return route.fulfill(path=WEB / 'styles.css')
        if path == '/v1/wallet-ledger/runs' and req.method == 'POST':
            sent.append(req.post_data_json)
            if len(sent) == 1:
                return route.abort()
            return route.fulfill(json=RUN)
        if path.startswith('/v1/') and path[3:] in data:
            return route.fulfill(json=data[path[3:]])
        errors.append(path)
        route.abort()

    page.route('**/*', respond)
    page.goto('https://paysplit.invalid/')
    def button(name):
        return page.get_by_role('button', name=name, exact=True)
    preview = button('Preview allocation')
    confirm = button('Confirm this allocation')
    preview.click()
    preview.click()
    expect(confirm).to_have_count(1)
    page.locator('[name=receipt_id]').select_option('b')
    expect(confirm).to_have_count(0)
    preview.click()
    button('Cancel preview').click()
    expect(confirm).to_have_count(0)
    preview.click()
    confirm.click()
    expect(page.get_by_text('Check split history', exact=False)).to_be_visible()
    expect(confirm).to_have_count(0)
    button('View split 2026-12').click()
    expect(page.get_by_text('Pending · reserved')).to_be_visible()
    # Synthetic failure case only. In service, reconcile uncertain writes before retrying.
    preview.click()
    confirm.click()
    expect(button('View transactions')).to_be_visible()
    expect(page.get_by_text('Skipped · insufficient funds')).to_be_visible()
    totals = page.get_by_text('Allocated to wallets:', exact=False).inner_text()
    assert '500.00' in totals and '300.00' not in totals and '0.00' in totals
    assert sent == [dict(receipt_id='b', fee_caps={}, revision='rev')] * 2
    button('Split rules').click()
    expect(page.get_by_text('Next expected split:', exact=False)).to_contain_text('2026')
    assert not errors, errors
    page.close()


if __name__ == '__main__':
    with sync_playwright() as p:
        chromium = p.chromium.launch()
        for width in (375, 1366):
            check(chromium, width)
            print('Passed at', width)
        chromium.close()
