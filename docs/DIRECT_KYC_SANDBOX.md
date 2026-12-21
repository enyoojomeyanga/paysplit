# Direct Dojah API sandbox verification

## Why

The hosted verification API returned a completed session with matching reference
and passing provider checks, but the government record did not match the sandbox
test account and its identifier was not usable. Do not approve that record
manually. This alternative is optional; the existing hosted flow stays available.

## Contract and limits

Official sources:
- https://docs.dojah.io/api-reference/get-started/sandbox-test-data
- https://docs.dojah.io/api-reference/individual-verification/nigeria/bvn-nin-selfie
- https://docs.dojah.io/api-reference/face-auth/liveness-check

The direct server sends the documented test NIN or BVN and the same
operator-configured Dojah-authorized synthetic test image to the face-match and
liveness endpoints on **sandbox.dojah.io** only. It requires both explicit
provider passes, a single detected face, a valid confidence score, a face match
score of at least 90, and exact case-insensitive registered-name agreement.
Only documented sample identifiers are accepted; if a returned identifier
contradicts the requested number (including visible digits of a mask), it fails.
Missing/masked identifiers are not reconstructed: the number comes from the
authenticated request to the matching endpoint for that exact sample identifier.

The public docs do not supply a usable biometric fixture or guarantee the
response contents for a particular account. Obtain an authorized **synthetic
sandbox test image** from Dojah, not a real person's photo, not a generated
liveness spoof, and not a government record portrait. The file is a private
operator input, not a customer's uploaded biometric. Neither raw identifiers,
images nor provider results are stored by PaySplit. The operator must confirm
the image provenance; the program can only validate its file format and size.
This is sandbox-only, not an actual person's KYC, and never production-ready.

## Enable safely (Windows PowerShell)

1. Obtain the provider-authorized JPEG or PNG test image (maximum 1 MiB).
   Save it in a private folder **outside Git**, e.g. C:\Users\HP\private.
2. Open the existing C:\Users\HP\paysplit\.env file in VS Code. Keep all
   existing variables. For NIN, add these exact keys with your actual file path:

       DOJAH_SANDBOX_DIRECT_ENABLED=0
       DOJAH_SANDBOX_DIRECT_NIN_SELFIE_FILE=C:/Users/HP/private/dojah-nin-test.jpg

   For BVN use DOJAH_SANDBOX_DIRECT_BVN_SELFIE_FILE with its corresponding
   authorized fixture. Configure only methods for which a fixture is provided.
3. From the PaySplit terminal, run this one explicit provider probe:

       .\.venv\Scripts\python.exe -m paysplit.preflight --env-file .env --dojah-direct NIN

   This checks the test NIN (70123456789) against the fixture and John Musa, and
   calls liveness. It creates no HePaid wallet and does not change any user.
   No private values, images or provider responses are printed. For BVN
   substitute BVN (documented sample 22222222222).
4. Only if the output says SANDBOX_BIOMETRIC_CHECKS_PASSED, set
   DOJAH_SANDBOX_DIRECT_ENABLED=1, save the file and restart PaySplit.
   No new database schema or registration is required.
5. Sign in as the existing synthetic test customer John Musa. Open Onboarding,
   choose Direct sandbox verification and the enabled method; enter the
   corresponding documented test number and click Verify and create salary
   account. Do not open the old hosted link. A successful operation finishes
   both Dojah checks and creates/independently reads the HePaid test wallet,
   then commits eligibility and wallet binding in the same database transaction.
   Use Get salary account to view the funding details again.

If the probe fails, leave the mode disabled. A name or identifier mismatch,
negative liveness, API rejection or lack of fixture is a genuine provider
contract/access blocker, not an excuse to bypass required KYC. A provider
timeout during wallet creation may leave a remote test wallet with no local
binding; retries use the identical stable per-user reference and idempotency
key, and must repeat both checks. Do not switch methods after an uncertain
wallet submission. Any mismatch requires operator reconciliation.

Existing confirmed wallet accounts are not re-provisioned via this route.
The direct workflow uses no HePaid webhook and does not alter API polling.
A local attempt ID (ps-direct-...) is not a provider verification reference;
it is only for fencing/audit. kyc-check reports the saved direct state without
sending this local reference to Dojah.

## Testing and remaining work

Unit/integration tests use in-process fake responses to test authorization,
strict provider parsing, no eligibility on failure, and atomic wallet binding.
They cannot establish that a particular Dojah sandbox responds successfully.
The opt-in probe and one actual end-to-end test are required before enabling
for reviewers. Never use real identities, real images or live funds.
