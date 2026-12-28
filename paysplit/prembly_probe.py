"""Inspect Prembly sandbox response compatibility without approving any identity."""
import base64
import http.client
import io
import json
import os
import re
import sys

from PIL import Image

CHECKS = {
    'BVN': ('bvn_w_face', '22222222222'),
    'NIN': ('nin_w_face', '12345678901'),
    'liveness': ('liveliness_check', None),
}
LIMIT = 4 * 1024 * 1024


def _request(key, route, body):
    conn = http.client.HTTPSConnection('api.prembly.com', timeout=15)
    try:
        conn.request('POST', '/api/v1/verification/api/' + route + '/',
                     json.dumps(body), {'X-API-Key': key, 'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError('HTTP error')
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError('Oversized response')
        return json.loads(raw)
    finally:
        conn.close()


def _inspect(kind, result):
    if not isinstance(result, dict):
        return 'INVALID_RESPONSE'
    billing = result.get('billing_info')
    reference = result.get('reference_id')
    if not (result.get('is_sandbox') is True and isinstance(reference, str)
            and reference.startswith('SBX-') and len(reference) > 4
            and isinstance(billing, dict) and billing.get('was_charged') is False
            and type(billing.get('amount')) in (int, float) and billing['amount'] == 0):
        return 'SANDBOX_OR_BILLING_UNCONFIRMED'
    data = result.get('data')
    if result.get('status') is not True or result.get('response_code') != '00':
        return 'REQUEST_REJECTED'
    if not isinstance(data, dict):
        return 'MISSING_SAMPLE'
    if kind == 'liveness':
        score = data.get('confidence')
        return ('SAMPLE_SCORE_PRESENT' if type(score) in (int, float) and 0 <= score <= 1
                else 'MISSING_OR_INVALID_SCORE')
    face = result.get('face_data', data.get('face_data'))
    if not isinstance(face, dict) or type(face.get('status')) is not bool:
        return 'MISSING_FACE_RESULT'
    if not face['status'] or face.get('response_code') != '00':
        return 'FACE_CHECK_UNCONFIRMED'
    record = data.get(kind.lower() + '_data', data)
    if not isinstance(record, dict) or record.get(kind.lower()) != CHECKS[kind][1]:
        return 'SAMPLE_ID_MISSING_OR_DIFFERENT'
    if not all(isinstance(record.get(field), str) and record[field].strip()
               for field in ('firstName', 'lastName')):
        return 'SAMPLE_NAME_FIELDS_UNAVAILABLE'
    return 'SAMPLE_FIELDS_PRESENT'


def probe(key):
    if not isinstance(key, str) or not re.fullmatch(r'test_sk_[A-Za-z0-9._-]+', key):
        return {'configuration': 'PREMBLY_SANDBOX_SECRET_KEY_REQUIRED'}
    # An arbitrary PNG exercises sandbox input validation without collecting faces.
    buffer = io.BytesIO()
    Image.new('RGB', (320, 320), 'gray').save(buffer, format='PNG')
    image = 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')
    report = {}
    for kind, (route, number) in CHECKS.items():
        body = {'image': image}
        if number:
            body['number'] = number
        try:
            status = _inspect(kind, _request(key, route, body))
        except Exception:
            status = 'REQUEST_OR_RESPONSE_ERROR'
        report[kind] = status
        if status in ('REQUEST_OR_RESPONSE_ERROR', 'SANDBOX_OR_BILLING_UNCONFIRMED', 'INVALID_RESPONSE'):
            break
    return report


def main():
    from dotenv import load_dotenv

    load_dotenv('.env', interpolate=False)
    report = probe(os.getenv('PREMBLY_SANDBOX_SECRET_KEY'))
    print(json.dumps(report, indent=2))
    return 0 if report == {'BVN': 'SAMPLE_FIELDS_PRESENT', 'NIN': 'SAMPLE_FIELDS_PRESENT',
                           'liveness': 'SAMPLE_SCORE_PRESENT'} else 1


if __name__ == '__main__':
    sys.exit(main())
