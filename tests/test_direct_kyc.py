"""Direct-mode provider contract, private inputs and financial gating."""
import json
from copy import deepcopy
from unittest.mock import Mock, MagicMock

import pytest

from paysplit.direct_kyc import DirectSandbox, TEST_IDS, PREFIX
from paysplit.dojah import DojahSandbox, KYCProviderError
from paysplit.domain import DomainError
from paysplit.hepaid_http import HePaidError
from paysplit.hepaid_ledger import WalletLedger
from paysplit.provisioning import Provisioning
from test_onboarding import env, record

IMAGE = 'unit-test-fixture-not-a-biometric-image'


def face_match(method='NIN'):
    # Synthetic response only; never transmitted.
    return {'entity': {'firstname': 'JOHN', 'surname': 'MUSA',
        method.lower(): TEST_IDS[method],
        'selfie_verification': {'match': True, 'confidence_value': 99}}}


def liveness():
    return {'entity': {'face': {'face_detected': True, 'multiface_detected': False},
                      'liveness': {'liveness_check': True, 'liveness_probability': 98}}}


def transport(method='NIN'):
    client = DojahSandbox('app', 'test-secret', 'widget')
    client._opener = MagicMock()
    response = client._opener.open.return_value.__enter__.return_value
    response.read.side_effect = [json.dumps(x).encode() for x in (face_match(method), liveness())]
    return client, DirectSandbox(client, {method: IMAGE})


@pytest.mark.parametrize('method', ['NIN', 'BVN'])
def test_direct_calls_exact_sandbox_endpoints_and_same_image(method):
    client, direct = transport(method)
    assert direct.verify(method, TEST_IDS[method], 'John', 'Musa') is True
    calls = client._opener.open.call_args_list
    assert len(calls) == 2
    first, second = [c.args[0] for c in calls]
    assert first.full_url == 'https://sandbox.dojah.io/api/v1/kyc/' + method.lower() + '/verify'
    assert second.full_url == 'https://sandbox.dojah.io/api/v1/ml/liveness'
    assert first.get_header('Authorization') == 'test-secret'
    assert json.loads(first.data) == {method.lower(): TEST_IDS[method], 'selfie_image': IMAGE, 'threshold': 90}
    assert json.loads(second.data) == {'image': IMAGE}


@pytest.mark.parametrize('changes,code', [
    ({'firstname': 'Other'}, 'DIRECT_KYC_NAME_MISMATCH'),
    ({'first_name': 'Other'}, 'DIRECT_KYC_NAME_MISMATCH'),
    ({'nin': '7*****11111'}, 'DIRECT_KYC_IDENTIFIER_MISMATCH'),
    ({'nin': '00000000000'}, 'DIRECT_KYC_IDENTIFIER_MISMATCH'),
    ({'selfie_verification': {'match': False, 'confidence_value': 99}}, 'DIRECT_KYC_FACE_MATCH_FAILED'),
    ({'selfie_verification': {'match': True, 'confidence_value': 89}}, 'DIRECT_KYC_FACE_MATCH_FAILED'),
])
def test_rejects_conflicting_or_failed_identity_checks(changes, code):
    client = Mock()
    data = face_match()
    data['entity'].update(changes)
    client._request.return_value = data
    with pytest.raises(DomainError, match=code):
        DirectSandbox(client, {'NIN': IMAGE}).verify('NIN', TEST_IDS['NIN'], 'John', 'Musa')
    client._request.assert_called_once()


@pytest.mark.parametrize('number', [None, '7*****56789'])
def test_request_bound_missing_or_consistent_mask(number):
    client = Mock()
    data = face_match()
    data['entity']['nin'] = number
    client._request.side_effect = [data, liveness()]
    assert DirectSandbox(client, {'NIN': IMAGE}).verify('NIN', TEST_IDS['NIN'], 'John', 'Musa')


@pytest.mark.parametrize('live', [
    {'entity': {'face': {'face_detected': True, 'multiface_detected': True},
                'liveness': {'liveness_check': True, 'liveness_probability': 98}}},
    {'entity': {'face': {'face_detected': True, 'multiface_detected': False},
                'liveness': {'liveness_check': False, 'liveness_probability': 98}}},
    {'entity': {'face': {'face_detected': True, 'multiface_detected': False},
                'liveness': {'liveness_check': 'true', 'liveness_probability': 98}}},
    {'entity': {'face': {'face_detected': True, 'multiface_detected': False},
                'liveness': {'liveness_check': True, 'liveness_probability': '98'}}},
])
def test_rejects_failed_liveness(live):
    client = Mock()
    client._request.side_effect = [face_match(), live]
    with pytest.raises(DomainError, match='DIRECT_KYC_LIVENESS_FAILED'):
        DirectSandbox(client, {'NIN': IMAGE}).verify('NIN', TEST_IDS['NIN'], 'John', 'Musa')


def test_rejects_fake_success_or_invalid_inputs():
    client = Mock()
    direct = DirectSandbox(client, {'NIN': IMAGE})
    with pytest.raises(DomainError, match='SANDBOX_TEST_IDENTIFIER_REQUIRED'):
        direct.verify('NIN', '00000000000', 'John', 'Musa')
    with pytest.raises(DomainError, match='DIRECT_KYC_NOT_CONFIGURED'):
        direct.verify('BVN', TEST_IDS['BVN'], 'John', 'Musa')
    client._request.assert_not_called()
    for response in [{'success': True}, {'status': False, **face_match()},
                     {'entity': {'selfie_verification': {'match': True}}}]:
        client._request.return_value = response
        with pytest.raises(KYCProviderError):
            direct.verify('NIN', TEST_IDS['NIN'], 'John', 'Musa')


def test_fixture_opt_in_and_private_image_validation(tmp_path, monkeypatch):
    from PIL import Image
    monkeypatch.delenv('DOJAH_SANDBOX_DIRECT_ENABLED', raising=False)
    monkeypatch.delenv('DOJAH_SANDBOX_DIRECT_BVN_SELFIE_FILE', raising=False)
    path = tmp_path / 'private-test.png'
    monkeypatch.setenv('DOJAH_SANDBOX_DIRECT_NIN_SELFIE_FILE', str(path))
    assert DirectSandbox.from_env(Mock()).methods == ()
    with pytest.raises(ValueError, match='Invalid private'):
        DirectSandbox.from_env(Mock(), probe=True)
    # Blank PNG used only for offline format validation, never a liveness input.
    Image.new('RGB', (4, 4)).save(path)
    assert DirectSandbox.from_env(Mock(), probe=True).methods == ('NIN',)
    monkeypatch.setenv('DOJAH_SANDBOX_DIRECT_ENABLED', '1')
    assert DirectSandbox.from_env(Mock()).methods == ('NIN',)


def setup(env):
    s, k, user, hosted, now = env
    k.profile(user, 'NG', '09011111111')
    k.start(user, 'NIN')
    now[0] += 15
    hosted.result.return_value = record('NIN', verification_status='Failed')
    assert k.refresh(user)['status'] == 'rejected'
    now[0] += 45
    client = Mock()
    client._request.side_effect = [face_match(), liveness()]
    k.direct = DirectSandbox(client, {'NIN': IMAGE, 'BVN': IMAGE})
    ledger = WalletLedger(s); ledger.migrate()
    remote = Mock()
    remote.product.return_value = {'mode':'Test','productId':'product','organizationId':'org'}
    wallet = {'reference': 'ps-wallet-' + user, 'id': 'provider-wallet',
              'mode': 'Test', 'currency': 'NGN', 'productId': 'product',
              'organizationId': 'org', 'status': 'Active', 'customer': {'externalId': user},
              'fundingAccount': {'accounts': [{'accountNumber': '0000000001',
              'accountName': 'Test User', 'bankName': 'Sandbox Bank', 'bankCode': '035'}]}}
    remote.create_wallet.return_value = deepcopy(wallet)
    remote.wallet.return_value = deepcopy(wallet)
    p = Provisioning(k, ledger, remote, product_id='product', organization_id='org')
    return s, k, user, client, remote, p, now


def test_success_is_atomic_and_reuses_account(env):
    s, k, user, client, remote, p, now = setup(env)
    assert not k.status(user)['eligible']
    assert p.verify_direct(user, 'NIN', TEST_IDS['NIN'])['accounts'][0]['accountNumber'] == '0000000001'
    assert k.status(user)['eligible']
    assert not k.status(user).get('verification_url')
    assert p.provision(user)['status'] == 'active'
    assert remote.create_wallet.call_count == 1
    assert remote.create_wallet.call_args.kwargs['number'] == TEST_IDS['NIN']
    assert remote.create_wallet.call_args.kwargs['idempotency_key'] == 'ps-wallet-' + user
    with s.connect() as c:
        row = dict(c.execute('SELECT * FROM kyc_profiles WHERE user_id=?',(user,)).fetchone())
        assert row['reference'].startswith(PREFIX)
        assert TEST_IDS['NIN'] not in json.dumps(row) and IMAGE not in json.dumps(row)
        assert c.execute('SELECT COUNT(*) FROM hp_wallet_binding').fetchone()[0] == 1
    with pytest.raises(DomainError, match='ALREADY_VERIFIED'):
        p.verify_direct(user, 'NIN', TEST_IDS['NIN'])
    with pytest.raises(DomainError, match='NO_ACTIVE_VERIFICATION'):
        k.refresh(user)


def test_liveness_failure_never_creates_wallet_and_can_use_hosted(env):
    s, k, user, client, remote, p, now = setup(env)
    fail = liveness(); fail['entity']['liveness']['liveness_check'] = False
    client._request.side_effect = [face_match(), fail]
    with pytest.raises(DomainError, match='DIRECT_KYC_LIVENESS_FAILED'):
        p.verify_direct(user, 'NIN', TEST_IDS['NIN'])
    remote.create_wallet.assert_not_called()
    assert not k.status(user)['eligible']
    now[0] += 31
    assert k.start(user, 'NIN')['verification_url']


def test_wallet_failure_remains_restricted_and_retry_method_locked(env):
    s, k, user, client, remote, p, now = setup(env)
    remote.create_wallet.side_effect = HePaidError('provider_failure')
    with pytest.raises(HePaidError):
        p.verify_direct(user, 'NIN', TEST_IDS['NIN'])
    assert not k.status(user)['eligible']
    with s.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM hp_wallet_binding').fetchone()[0] == 0
    now[0] += 31
    with pytest.raises(DomainError, match='DIRECT_VERIFICATION_METHOD_LOCKED'):
        p.verify_direct(user, 'BVN', TEST_IDS['BVN'])
    with pytest.raises(DomainError, match='DIRECT_VERIFICATION_RETRY_REQUIRED'):
        k.start(user, 'NIN')
    client._request.side_effect = [face_match(), liveness()]
    remote.create_wallet.side_effect = None
    assert p.verify_direct(user, 'NIN', TEST_IDS['NIN'])['status'] == 'active'
    assert len({call.kwargs['idempotency_key'] for call in remote.create_wallet.call_args_list}) == 1


def test_wrong_wallet_owner_and_invalidated_attempt_never_unblock(env):
    s, k, user, client, remote, p, now = setup(env)
    remote.wallet.return_value['customer']['externalId'] = 'other-user'
    with pytest.raises(HePaidError):
        p.verify_direct(user, 'NIN', TEST_IDS['NIN'])
    assert not k.status(user)['eligible']
    now[0] += 31
    def revoke(*args, **kwargs):
        k.invalidate(user)
        return True
    k.direct.verify = revoke
    remote.create_wallet.reset_mock()
    with pytest.raises(DomainError, match='VERIFICATION_SUPERSEDED'):
        p.verify_direct(user, 'NIN', TEST_IDS['NIN'])
    remote.create_wallet.assert_not_called()
    assert k.status(user)['status'] == 'reverification_required'


def test_authenticated_direct_api_rejects_real_identifiers_and_client_assertions(env):
    from fastapi.testclient import TestClient
    from paysplit.api import create_app
    from paysplit.auth import Auth
    s, k, user, client, remote, p, now = setup(env)
    auth = Auth(s, Mock(), clock=lambda: now[0])
    p.ledger.reconciliation = True
    app = create_app(s, auth=auth, wallet_ledger=p.ledger,
                     onboarding=k, provisioning=p)
    path = '/v1/onboarding/direct-verification'
    with TestClient(app) as browser:
        body = {'method': 'NIN', 'number': TEST_IDS['NIN']}
        assert browser.post(path, json=body).status_code == 401
        token = auth.login('kyc@example.com', 'long fixture password', 'peer')['access_token']
        headers = {'Authorization': 'Bearer ' + token}
        r = browser.get('/v1/onboarding', headers=headers)
        assert r.json()['direct_methods'] == ['NIN', 'BVN']
        assert browser.post(path, json=body | {'approved': True}, headers=headers).status_code == 422
        assert browser.post(path, json=body | {'number': '00000000000'}, headers=headers).status_code == 422
        client._request.assert_not_called()
        r = browser.post(path, json=body, headers=headers)
        assert r.status_code == 200, r.json()
        assert r.headers['Cache-Control'] == 'no-store'
        assert TEST_IDS['NIN'] not in r.text and IMAGE not in r.text
        assert browser.get('/v1/onboarding', headers=headers).json()['eligible']
        assert browser.get('/v1/onboarding/salary-account', headers=headers).status_code == 200
    from paysplit.kyc_diagnostics import inspect_verification
    assert inspect_verification(s, k.provider, 'kyc@example.com') == {
        'status': 'DIRECT_SANDBOX_ATTEMPT', 'saved_status': 'approved'}


def test_direct_probe_opt_in_is_private(monkeypatch):
    from paysplit import preflight
    import os
    settings = {'PAYSPLIT_AUTH_MODE': 'smtp', 'PAYSPLIT_WALLET_SANDBOX': '1',
                'HEPAID_SYNC_MODE': 'reconciliation'}
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    for name in ('PAYSPLIT_LOCAL_ONLY','PAYSPLIT_DEV_TOKENS','DOJAH_SANDBOX_DIRECT_ENABLED'):
        monkeypatch.delenv(name, raising=False)
    direct = Mock(methods=('NIN',))
    direct.verify.return_value = True
    client = Mock()
    monkeypatch.setattr(preflight.DojahSandbox, 'from_env', Mock(return_value=client))
    configure = Mock(return_value=direct)
    monkeypatch.setattr(preflight.DirectSandbox, 'from_env', configure)
    assert 'dojah_direct' not in preflight.report()
    configure.assert_not_called()
    r = preflight.report(dojah_direct='NIN')
    assert r['dojah_direct'] == {'status':'SANDBOX_BIOMETRIC_CHECKS_PASSED','method':'NIN'}
    direct.verify.assert_called_once_with('NIN', TEST_IDS['NIN'], 'John', 'Musa')
    direct.verify.side_effect = KYCProviderError('private provider content')
    r = preflight.report(dojah_direct='NIN')
    assert r['dojah_direct']['status'] == 'PROBE_FAILED'
    assert 'private provider content' not in json.dumps(r)


def test_product_scope_mismatch_never_creates_wallet(env):
    s, k, user, client, remote, p, now = setup(env)
    remote.product.return_value['organizationId'] = 'wrong-org'
    with pytest.raises(HePaidError):
        p.verify_direct(user, 'NIN', TEST_IDS['NIN'])
    remote.create_wallet.assert_not_called()
    assert not k.status(user)['eligible']
