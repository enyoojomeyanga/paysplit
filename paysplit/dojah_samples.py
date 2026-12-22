"""Read-only Dojah sandbox lookup diagnostics. Never use this as KYC evidence."""
import json
import logging
import os
import re

# https://docs.dojah.io/api-reference/get-started/sandbox-test-data
SAMPLES = {'BVN': '22222222222', 'NIN': '70123456789'}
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
        match = 'MATCH' if [x.strip().casefold() for x in names] == ['john', 'musa'] else 'DIFFERENT'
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
    return {'john_musa': match, 'identifier': kind}


def probe(client):
    report = {}
    for method, path in [('BVN', 'bvn/full?bvn='), ('NIN', 'nin?nin=')]:
        try:
            data = client._request(BASE + path + SAMPLES[method], max_body=4194304)
            report[method] = inspect_sample(data, method)
        except Exception:
            report[method] = {'status': 'LOOKUP_FAILED'}
    return report


def main():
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
    result = probe(client)
    print(json.dumps({'lookups_only': result, 'liveness': 'NOT_TESTED',
                      'wallet': 'NOT_TESTED'}, indent=2))
    return int(any('status' in row for row in result.values()))


if __name__ == '__main__':
    raise SystemExit(main())
