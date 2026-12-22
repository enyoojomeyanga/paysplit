import json
from unittest import TestCase
from unittest.mock import Mock
from paysplit.dojah_samples import inspect_sample, probe


class SampleChecks(TestCase):
    def test_fixed_sandbox_only(self):
        client = Mock()
        client._request.return_value = {'entity': {'first_name': ' JOHN ', 'last_name': 'Musa',
                                                   'bvn': '22222222222', 'nin': '70123456789'}}
        report = probe(client)
        self.assertEqual([c.args for c in client._request.call_args_list], [
            ('https://sandbox.dojah.io/api/v1/kyc/bvn/full?bvn=22222222222',),
            ('https://sandbox.dojah.io/api/v1/kyc/nin?nin=70123456789',)])
        for row in report.values():
            self.assertEqual(row, {'john_musa': 'MATCH', 'identifier': 'EXACT_TEST_ID'})

    def test_missing_masked_and_mismatched(self):
        for value, kind in [(None, 'MISSING'), ('2*****234567', 'MASKED'),
                            ('12345678901', 'DIFFERENT_ID'), (True, 'OTHER_FORMAT')]:
            row = inspect_sample({'entity': {'bvn': value, 'first_name': 'Private',
                                             'last_name': 'Record'}}, 'BVN')
            self.assertEqual(row, {'john_musa': 'DIFFERENT', 'identifier': kind})

    def test_errors_sanitized_and_independent(self):
        client = Mock()
        client._request.side_effect = [ValueError('private'), {'entity': {'photo': 'private'}}]
        report = probe(client)
        self.assertNotIn('private', json.dumps(report))
        self.assertEqual(report['BVN']['status'], 'LOOKUP_FAILED')
        self.assertEqual(report['NIN']['john_musa'], 'MISSING')

    def test_invalid_records(self):
        for obj in [None, [], {}, {'entity': []}, {'status': False, 'entity': {}},
                    {'entity': {'error': 'private'}}]:
            self.assertEqual(inspect_sample(obj, 'BVN'), {'status': 'UNEXPECTED_RESPONSE'})
