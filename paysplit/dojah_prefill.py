"""Optional EasyOnboard prefill for the local sandbox tests only.

These request values must never be used as verification evidence.
https://docs.dojah.io/api-reference/widget-sdks/web-javascript
https://docs.dojah.io/api-reference/get-started/sandbox-test-data
"""
import os


# Observed sandbox lookup responses. Never substitute these for account names.
SAMPLE_NAMES = {'NIN': ('John', 'Musa'), 'BVN': ('John', 'Adamu')}
SAMPLE_IDS = {'NIN': '70123456789', 'BVN': '22222222222'}


def matches_sample(method, first, last):
    return (method in SAMPLE_NAMES and isinstance(first, str) and isinstance(last, str)
            and (first.strip().casefold(), last.strip().casefold())
            == tuple(part.casefold() for part in SAMPLE_NAMES[method]))


def hosted_request(widget, user, method, first, last):
    body = {'widget_id': widget, 'type': method.lower() + '_with_selfie',
            'first_name': first, 'last_name': last, 'metadata': {'customer_id': user}}
    enabled = os.getenv('DOJAH_SANDBOX_SAMPLE_PREFILL', '0')
    if enabled not in ('0', '1'):
        raise ValueError('Invalid sandbox sample prefill setting')
    if enabled == '1' and matches_sample(method, first, last):
        body['gov_data'] = {method.lower(): SAMPLE_IDS[method]}
    return body
