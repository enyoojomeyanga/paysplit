"""Optional EasyOnboard prefill for the local John Musa sandbox test only.

These request values must never be used as verification evidence.
https://docs.dojah.io/api-reference/widget-sdks/web-javascript
https://docs.dojah.io/api-reference/get-started/sandbox-test-data
"""
import os


def hosted_request(widget, user, method, first, last):
    body = {'widget_id': widget, 'type': method.lower() + '_with_selfie',
            'first_name': first, 'last_name': last, 'metadata': {'customer_id': user}}
    enabled = os.getenv('DOJAH_SANDBOX_SAMPLE_PREFILL', '0')
    if enabled not in ('0', '1'):
        raise ValueError('Invalid sandbox sample prefill setting')
    if enabled == '1' and (first.strip().casefold(), last.strip().casefold()) == ('john', 'musa'):
        numbers = {'NIN': '70123456789', 'BVN': '22222222222'}
        body['gov_data'] = {method.lower(): numbers[method]}
    return body
