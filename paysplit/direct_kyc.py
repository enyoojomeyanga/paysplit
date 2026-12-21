"""Opt-in Dojah sandbox API verification with provider-authorized test images.

Never accepts customer photos or real identity numbers. The same configured
test image is sent to both provider endpoints; no response or image is stored.
A sandbox pass is simulated provider evidence, not a real-person verification.
"""
import base64
import io
import os
import re
from pathlib import Path

from .domain import DomainError
from .dojah import KYCProviderError, MAX_RESULT_BODY

TEST_IDS = {'NIN': '70123456789', 'BVN': '22222222222'}
SANDBOX_API = 'https://sandbox.dojah.io/api/v1'
MAX_IMAGE = 1024 * 1024
PREFIX = 'ps-direct-'


def _fixture(path):
    from PIL import Image
    try:
        with Path(path).open('rb') as f:
            raw = f.read(MAX_IMAGE + 1)
        if not raw or len(raw) > MAX_IMAGE:
            raise ValueError()
        with Image.open(io.BytesIO(raw)) as image:
            if image.format not in ('JPEG', 'PNG') or not (
                1 <= image.width <= 4096 and 1 <= image.height <= 4096
            ):
                raise ValueError()
            image.verify()
        return base64.b64encode(raw).decode('ascii')
    except Exception:
        raise ValueError('Invalid private Dojah sandbox test image') from None


def _entity(payload):
    if (not isinstance(payload, dict) or payload.get('status', True) is not True
        or payload.get('success', True) is not True or payload.get('error')
        or not isinstance(payload.get('entity'), dict)):
        raise KYCProviderError('INVALID_PROVIDER_RESPONSE')
    entity = payload['entity']
    if (entity.get('status', True) is not True or entity.get('success', True) is not True
        or entity.get('error') or 'entity' in entity):
        raise KYCProviderError('INVALID_PROVIDER_RESPONSE')
    return entity


def _score(value):
    return type(value) in (int, float) and 0 <= value <= 100


def _name(entity, aliases, expected):
    values = [entity[k] for k in aliases if k in entity]
    return bool(values) and all(isinstance(v, str) and
        v.strip().casefold() == expected.strip().casefold() for v in values)


def _number_consistent(entity, method, number):
    # Request-bound identity verification establishes the submitted identifier.
    # If the provider echoes an identifier, visible digits must not contradict
    # the request. Never reconstruct a number from masked provider output.
    if method.lower() not in entity or entity[method.lower()] is None:
        return True
    other = entity[method.lower()]
    return (isinstance(other, str) and re.fullmatch(r'[0-9*]{11}', other)
            and any(c.isdigit() for c in other)
            and all(c == '*' or c == n for c, n in zip(other, number)))


class DirectSandbox:
    def __init__(self, client, fixtures):
        self.client = client
        self._fixtures = dict(fixtures)

    @classmethod
    def from_env(cls, client, *, probe=False):
        enabled = os.environ.get('DOJAH_SANDBOX_DIRECT_ENABLED', '0')
        if enabled not in ('0', '1'):
            raise ValueError('Invalid direct sandbox mode')
        if enabled == '0' and not probe:
            return cls(client, {})
        fixtures = {}
        for method in TEST_IDS:
            path = os.environ.get('DOJAH_SANDBOX_DIRECT_' + method + '_SELFIE_FILE', '').strip()
            if path:
                # Operator must establish that this is a provider-approved
                # synthetic fixture; image validation cannot establish provenance.
                fixtures[method] = _fixture(path)
        if not fixtures:
            raise ValueError('No authorized Dojah sandbox test image configured')
        return cls(client, fixtures)

    @property
    def methods(self):
        return tuple(m for m in TEST_IDS if m in self._fixtures)

    def verify(self, method, number, first, last):
        if method not in self.methods:
            raise DomainError('DIRECT_KYC_NOT_CONFIGURED')
        if number != TEST_IDS[method]:
            raise DomainError('SANDBOX_TEST_IDENTIFIER_REQUIRED')
        image = self._fixtures[method]
        result = _entity(self.client._request(
            SANDBOX_API + '/kyc/' + method.lower() + '/verify',
            {method.lower(): number, 'selfie_image': image, 'threshold': 90},
            max_body=MAX_RESULT_BODY))
        selfie = result.get('selfie_verification')
        if not isinstance(selfie, dict) or type(selfie.get('match')) is not bool:
            raise KYCProviderError('INVALID_PROVIDER_RESPONSE')
        score = selfie.get('confidence_value')
        if not _score(score):
            raise KYCProviderError('INVALID_PROVIDER_RESPONSE')
        if not selfie['match'] or score < 90:
            raise DomainError('DIRECT_KYC_FACE_MATCH_FAILED')
        if not (_name(result, ('first_name', 'firstname'), first)
                and _name(result, ('last_name', 'surname', 'lastname'), last)):
            raise DomainError('DIRECT_KYC_NAME_MISMATCH')
        if not _number_consistent(result, method, number):
            raise DomainError('DIRECT_KYC_IDENTIFIER_MISMATCH')
        result = _entity(self.client._request(
            SANDBOX_API + '/ml/liveness', {'image': image},
            max_body=MAX_RESULT_BODY))
        face, liveness = result.get('face'), result.get('liveness')
        if not isinstance(face, dict) or not isinstance(liveness, dict):
            raise KYCProviderError('INVALID_PROVIDER_RESPONSE')
        if (face.get('face_detected') is not True
            or face.get('multiface_detected') is not False
            or liveness.get('liveness_check') is not True
            or not _score(liveness.get('liveness_probability'))):
            raise DomainError('DIRECT_KYC_LIVENESS_FAILED')
        # No identity/biometric response is returned or persisted.
        return True
