# Payment sandbox integration — provider boundary

Status: provider-neutral implementation, NOT a working HePaid integration. No provider-specific endpoints, signature scheme, credentials, or sandbox capabilities have been verified. No payment calls can be made through the normal application factory. Do not deploy an injected test adapter.

## Implemented
- Separate normalized ledger processing from the synthetic webhook protocol; preserve financial and event deduplication.
- A concrete adapter must authenticate the original body and headers using its own documented scheme, then fetch independently authenticated transaction evidence. The boundary strictly checks the normalized event and corresponding evidence before posting. Provider evidence must include the authoritative account, amount in integer kobo, currency, reference and outcome; the adapter must never simply echo the webhook.
- Optional admin test-pay-in initiation and lookup. Require an active administrator, an eligible recipient user and exactly one known collection account. Persist an idempotency key before submission; do not submit duplicate requests. Unknown outcomes require investigation and are never automatically resent. Submission is not settlement and does not credit money. Provider events alone can confirm credits.
- Payment routes are disabled unless an adapter is explicitly injected with real credential mode. The sandbox property is an adapter contract, not proof of vendor sandbox isolation. No environment-driven activation or live mode.
- The same normalized ledger logic handles pending/terminal payout events; no external payout dispatch adapter is supplied.

## Needed from HePaid
1. Official API reference or export of its sandbox docs (OpenAPI/Postman acceptable; remove secret values).
2. Sandbox base URL, test key authentication and test/live separation.
3. Dedicated virtual collection account creation, account status and ownership mapping.
4. Test salary pay-in/simulation that generates authentic provider events.
5. Raw webhook signature scheme, event IDs, replay behavior, retry policy and sample redacted payloads.
6. Independent payment verification/status endpoints; beneficiary lookup, recipient creation, payout dispatch and verification including idempotency semantics.
7. Statement/reconciliation endpoint, pagination, fees, reversals, settlement semantics, supported currency and limits.

Do not send passwords, API keys, real BVN/NIN or customer bank information in chat or GitHub. Use sandbox credentials in private runtime environment variables only after the adapter is reviewed.

## Remaining limitations
No actual HePaid account provisioning, bank lookup, transfer dispatch, webhook parser, remote statement fetching, fee or reversal processing. Pay-in request status is submission status, not correlated settlement status; no automated recovery of unknown requests. Requires dedicated clean database, no mixing of fixture data with external provider identifiers, adapter-specific namespace and activation review, independent sandbox end-to-end tests, webhook retry/quarantine and operational limits. Local pay-in deduplication is not proof of provider-side idempotency. Real SMTP and database hosting also await configuration.
