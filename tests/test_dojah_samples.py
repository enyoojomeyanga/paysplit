import json
from unittest import TestCase
from unittest.mock import Mock, patch
from paysplit.dojah_samples import inspect_sample, probe, hosted_bvn


class SampleChecks(TestCase):
    def test_fixed_sandbox_only(self):
        client = Mock()
        client._request.side_effect = [
            {'entity': {'first_name': ' JOHN ', 'last_name': 'Adamu', 'bvn': '22222222222'}},
            {'entity': {'first_name': 'John', 'last_name': 'Musa', 'nin': '70123456789'}}]
        report = probe(client)
        self.assertEqual([c.args for c in client._request.call_args_list], [
            ('https://sandbox.dojah.io/api/v1/kyc/bvn/full?bvn=22222222222',),
            ('https://sandbox.dojah.io/api/v1/kyc/nin?nin=70123456789',)])
        for row in report.values():
            self.assertEqual(row, {'sample_name': 'MATCH', 'identifier': 'EXACT_TEST_ID'})

    def test_missing_masked_and_mismatched(self):
        for value, kind in [(None, 'MISSING'), ('2*****234567', 'MASKED'),
                            ('12345678901', 'DIFFERENT_ID'), (True, 'OTHER_FORMAT')]:
            row = inspect_sample({'entity': {'bvn': value, 'first_name': 'Private',
                                             'last_name': 'Record'}}, 'BVN')
            self.assertEqual(row, {'sample_name': 'DIFFERENT', 'identifier': kind})

    def test_errors_sanitized_and_independent(self):
        client = Mock()
        client._request.side_effect = [ValueError('private'), {'entity': {'photo': 'private'}}]
        report = probe(client)
        self.assertNotIn('private', json.dumps(report))
        self.assertEqual(report['BVN']['status'], 'LOOKUP_FAILED')
        self.assertEqual(report['NIN']['sample_name'], 'MISSING')

    def test_invalid_records(self):
        for obj in [None, [], {}, {'entity': []}, {'status': False, 'entity': {}},
                    {'entity': {'error': 'private'}}]:
            self.assertEqual(inspect_sample(obj, 'BVN'), {'status': 'UNEXPECTED_RESPONSE'})

    @patch.dict('os.environ', DOJAH_SANDBOX_SAMPLE_PREFILL='1')
    def test_isolated_initial_bvn(self):
        client = Mock()
        client.initiate.return_value = ('private-ref', 'private-code')
        client.result.return_value = {'reference_id': 'private-ref', 'id_type': 'BVN'}
        extract = Mock(return_value={'first_name': 'John', 'last_name': 'Adamu', 'bvn': '22222222222'})
        self.assertEqual(hosted_bvn(client, extract), {'sample_name': 'MATCH', 'identifier': 'EXACT_TEST_ID'})
        self.assertEqual(client.initiate.call_args.args[1:], ('BVN', 'John', 'Adamu'))
        client.result.assert_called_once_with('private-ref')
        client.result.return_value = {'reference_id': 'other'}
        self.assertEqual(hosted_bvn(client, extract)['status'], 'UNEXPECTED_RECORD')
        client.result.side_effect = ValueError('private')
        self.assertEqual(hosted_bvn(client, extract)['status'], 'INITIAL_RESULT_UNAVAILABLE')

    @patch.dict('os.environ', DOJAH_SANDBOX_SAMPLE_PREFILL='0')
    def test_no_unprefilled_session(self):
        client = Mock()
        self.assertEqual(hosted_bvn(client, Mock())['status'], 'PREFILL_DISABLED')
        client.initiate.assert_not_called()
