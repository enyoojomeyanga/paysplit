import os
import unittest
from unittest.mock import patch

from paysplit.dojah_prefill import hosted_request


class HostedPrefillTests(unittest.TestCase):
    def test_default_unchanged(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(hosted_request('w', 'u', 'NIN', 'John', 'Musa'), {
                'widget_id': 'w', 'type': 'nin_with_selfie', 'first_name': 'John',
                'last_name': 'Musa', 'metadata': {'customer_id': 'u'}})

    @patch.dict(os.environ, DOJAH_SANDBOX_SAMPLE_PREFILL='1')
    def test_only_selected_number(self):
        for method, number in [('NIN', '70123456789'), ('BVN', '22222222222')]:
            body = hosted_request('w', 'u', method, ' JOHN ', 'Musa' if method == 'NIN' else 'Adamu')
            self.assertEqual(body['gov_data'], {method.lower(): number})
            self.assertEqual(body['type'], method.lower() + '_with_selfie')
            self.assertEqual(body['metadata'], {'customer_id': 'u'})

    @patch.dict(os.environ, DOJAH_SANDBOX_SAMPLE_PREFILL='1')
    def test_other_names_unchanged(self):
        for method, wrong in [('NIN', 'Adamu'), ('BVN', 'Musa')]:
            self.assertNotIn('gov_data', hosted_request('w', 'u', method, 'John', wrong))
        for first, last in [('John', 'Tester'), ('Test', 'Musa')]:
            self.assertNotIn('gov_data', hosted_request('w', 'u', 'NIN', first, last))

    @patch.dict(os.environ, DOJAH_SANDBOX_SAMPLE_PREFILL='true')
    def test_bad_flag(self):
        with self.assertRaises(ValueError):
            hosted_request('w', 'u', 'BVN', 'John', 'Musa')
