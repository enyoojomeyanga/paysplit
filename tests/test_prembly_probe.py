import json
import unittest
from unittest.mock import patch

from paysplit import prembly_probe as p


def sample(kind):
    data = {'confidence': 0.98} if kind == 'liveness' else {
        kind.lower(): p.CHECKS[kind][1], 'firstName': 'Example', 'lastName': 'Tester'}
    return dict(is_sandbox=True, reference_id='SBX-example', status=True, response_code='00',
                billing_info={'was_charged': False, 'amount': 0}, data=data,
                face_data={'status': True, 'response_code': '00'})


class ProbeTests(unittest.TestCase):
    @patch.object(p, '_request')
    def test_key_filter(self, request):
        for key in [None, '', 'live_sk_example', 'test_pk_example', 'test_sk_', 'test_sk_x\n']:
            self.assertIn('configuration', p.probe(key))
        request.assert_not_called()

    @patch.object(p, '_request')
    def test_three_requests_only_synthetic_input(self, request):
        request.side_effect = [sample(k) for k in p.CHECKS]
        report = p.probe('test_sk_example')
        self.assertEqual(list(report.values()), ['SAMPLE_FIELDS_PRESENT'] * 2 + ['SAMPLE_SCORE_PRESENT'])
        self.assertNotIn('Tester', json.dumps(report))
        self.assertEqual(request.call_count, 3)
        for call, (route, number) in zip(request.call_args_list, p.CHECKS.values()):
            self.assertEqual(call.args[1], route)
            self.assertEqual(call.args[2].get('number'), number)
            self.assertTrue(call.args[2]['image'].startswith('data:image/png;base64,'))

    @patch.object(p, '_request')
    def test_stop_on_unconfirmed_sandbox_or_billing(self, request):
        for change in [dict(is_sandbox=1), dict(reference_id='VER-example'),
                       dict(billing_info={'amount': 1, 'was_charged': True}), dict(billing_info={})]:
            request.reset_mock()
            request.return_value = sample('BVN') | change
            self.assertEqual(p.probe('test_sk_example'), {'BVN': 'SANDBOX_OR_BILLING_UNCONFIRMED'})
            self.assertEqual(request.call_count, 1)

    def test_missing_and_mismatched_fields(self):
        r = sample('NIN')
        r['data']['nin'] = 'different'
        self.assertEqual(p._inspect('NIN', r), 'SAMPLE_ID_MISSING_OR_DIFFERENT')
        r['face_data']['status'] = False
        self.assertEqual(p._inspect('NIN', r), 'FACE_CHECK_UNCONFIRMED')
        for score in [True, -1, 2, None, float('nan')]:
            self.assertEqual(p._inspect('liveness', sample('liveness') | {'data': {'confidence': score}}),
                             'MISSING_OR_INVALID_SCORE')

    @patch.object(p, '_request', side_effect=ValueError('sensitive detail'))
    def test_errors_are_sanitized(self, request):
        self.assertEqual(p.probe('test_sk_example'), {'BVN': 'REQUEST_OR_RESPONSE_ERROR'})

    @patch.object(p.http.client, 'HTTPSConnection')
    def test_redirect_is_not_followed(self, connect):
        conn = connect.return_value
        conn.getresponse.return_value.status = 302
        self.assertEqual(p.probe('test_sk_example'), {'BVN': 'REQUEST_OR_RESPONSE_ERROR'})
        connect.assert_called_once_with('api.prembly.com', timeout=15)
        conn.close.assert_called_once()
