"""Dojah sandbox samples. --hosted-bvn starts one isolated test session. Never use this as KYC evidence."""
import argparse
import json
import logging
import os
import re

# https://docs.dojah.io/api-reference/get-started/sandbox-test-data
from .dojah_prefill import SAMPLE_IDS as SAMPLES, SAMPLE_NAMES, matches_sample
BASE = 'https://sandbox.dojah.io/api/v1/kyc/'


def inspect_sample(payload, method):
    def valid(obj):
        return (isinstance(obj, dict) and obj.get('status', True) is True
                and obj.get('success', True) is True and not obj.get('error'))
    if not valid(payload) or not valid(payload.get('entity')):
        return {'status': 'UNEXPECTED_RESPONSE'}
    person = payload['entity']
    names = [person.get(field) for field in ('first_name', 'last_name')]
    if not all(isinstance(x, str) and x.strip() for x in names):
        match = 'MISSING'
    else:
        match = 'MATCH' if matches_sample(method, *names) else 'DIFFERENT'
    value = person.get(method.lower())
    if value is None or value == '':
        kind = 'MISSING'
    elif value == SAMPLES[method]:
        kind = 'EXACT_TEST_ID'
    elif isinstance(value, str) and re.fullmatch('[0-9]{11}', value):
        kind = 'DIFFERENT_ID'
    elif isinstance(value, str) and '*' in value:
        kind = 'MASKED'
    else:
        kind = 'OTHER_FORMAT'
    return {'sample_name': match, 'identifier': kind}


def probe(client):
    report = {}
    for method, path in [('BVN', 'bvn/full?bvn='), ('NIN', 'nin?nin=')]:
        try:
            data = client._request(BASE + path + SAMPLES[method], max_body=4194304)
            report[method] = inspect_sample(data, method)
        except Exception:
            report[method] = {'status': 'LOOKUP_FAILED'}
    return report


def hosted_bvn(client, extract):
    """Read only the initial hosted result. No customer, wallet or biometric input."""
    from uuid import uuid4
    if os.getenv('DOJAH_SANDBOX_SAMPLE_PREFILL') != '1':
        return {'status': 'PREFILL_DISABLED'}
    try:
        ref, _ = client.initiate('probe-' + uuid4().hex, 'BVN', *SAMPLE_NAMES['BVN'])
    except Exception:
        return {'status': 'INITIATION_FAILED'}
    try:
        record = client.result(ref)
        if record.get('reference_id') != ref or record.get('id_type') not in (None, 'BVN'):
            return {'status': 'UNEXPECTED_RECORD'}
        person = extract(record, 'BVN')
        if person is None:
            return {'status': 'NO_USABLE_INITIAL_RECORD'}
        return inspect_sample({'entity': person}, 'BVN')
    except Exception:
        return {'status': 'INITIAL_RESULT_UNAVAILABLE'}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--hosted-bvn', action='store_true',
                        help='Start one synthetic BVN sandbox session and inspect its initial record')
    args = parser.parse_args()
    from dotenv import load_dotenv
    from .dojah import DojahSandbox
    logging.getLogger('dotenv.main').disabled = True
    load_dotenv('.env', override=False, interpolate=False)
    if os.getenv('PAYSPLIT_WALLET_SANDBOX') != '1' or os.getenv('PAYSPLIT_AUTH_MODE') != 'smtp':
        raise SystemExit('Sandbox configuration required')
    try:
        client = DojahSandbox.from_env()
    except Exception:
        raise SystemExit('Check local Dojah sandbox settings') from None
    if args.hosted_bvn:
        from .dojah import government_identity
        os.environ['DOJAH_SANDBOX_SAMPLE_PREFILL'] = '1'
        result = {'initial_hosted_bvn': hosted_bvn(client, government_identity)}
        label = 'hosted_only'
    else:
        result = probe(client)
        label = 'lookups_only'
    print(json.dumps({label: result, 'liveness': 'NOT_TESTED',
                      'wallet': 'NOT_TESTED'}, indent=2))
    return int(any('status' in row for row in result.values()))


if __name__ == '__main__':
    raise SystemExit(main())
