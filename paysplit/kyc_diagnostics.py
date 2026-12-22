"""Read-only sandbox KYC diagnostics. Never print identity data or secrets."""
import re
from .dojah_prefill import matches_sample, SAMPLE_IDS

from .dojah import evaluate, government_identity
from .direct_kyc import PREFIX


def inspect_verification(store,provider,email):
    with store.connect() as c:
        row=c.execute(
            """SELECT k.reference,k.method,k.status,a.first_name,a.last_name
               FROM kyc_profiles k JOIN auth_identities a ON a.id=k.user_id
               WHERE LOWER(a.email)=LOWER(?) AND a.role='customer'""",
            (email.strip(),)).fetchone()
    if not row or not row['reference']:
        return {'status':'NO_VERIFICATION_FOUND'}
    if row['reference'].startswith(PREFIX):
        return {'status':'DIRECT_SANDBOX_ATTEMPT','saved_status':row['status']}
    result=provider.result(row['reference'])
    status=evaluate(result,row['reference'],row['method'])
    person=government_identity(result,row['method'])
    number=person.get(row['method'].lower()) if person else None
    return {
        'saved_status':row['status'],
        'provider_evaluation':status,
        'identity_record_available':person is not None,
        'name_match':bool(person and all(person[k].strip().casefold()==row[k].strip().casefold()
                                           for k in ('first_name','last_name'))),
        'matches_documented_sample_name':bool(person and
            matches_sample(row['method'], person['first_name'], person['last_name'])),
        'matches_test_identifier':bool(number and number == SAMPLE_IDS.get(row['method'])),
        'verified_identifier':('unavailable' if number is None or number=='' else
            'full_11_digits' if isinstance(number,str) and re.fullmatch(r'[0-9]{11}',number) else 'masked_or_invalid'),
    }
