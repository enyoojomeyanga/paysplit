# HePaid sandbox integration status

Sources: user-supplied Get Started text and seven-page API reference introduction (13 Dec 2026). No copyrighted PDF or credentials are committed.

## Shared HTTP contract implemented
- Fixed documented test URL; test secret key prefix hp_test_sk_; no public or live keys.
- Bearer authentication; certificate-validated HTTPS; redirects and environment proxy disabled.
- Strict JSON envelope and sanitized provider error code; bounded response; timeout; no automatic retries.
- GET /product, GET /transactions/{reference}, POST /transactions/{reference}/verify. Each independent verify uses a new idempotency key, as required. No ledger posting from raw returned data.
- Transaction amount: 100–10,000,000,000 minor units. These bounds apply to transactions, not necessarily transfers.
- Write retries must preserve the original idempotency key and body; fresh verification queries use fresh keys. 4xx responses can be cached; 5xx release the key according to reference. Rate limit 300/minute/key. Distributed request scheduling remains to be implemented.

## Capability evidence
API introduction pp. 4–6 lists virtual accounts, transfers, wallets, wallet credits, bank name enquiries and related errors. Direct-split organizations cannot reserve virtual accounts, hold wallets or dispatch transfers. A compatible balance-holding sandbox organization and supported NGN gateway are required. Gateway-specific fees and identity requirements remain unresolved. Availability for this specific product is not verified.

## Missing endpoint-specific contracts
The introduction is not the complete endpoint reference. Obtain create/read/verify transaction examples, create and retrieve virtual accounts, beneficiary bank list/name enquiry, create and query transfers, balances/statements, test pay-in or simulation, and webhook signature scheme and payloads. Do not assume routes or map hosted checkout to virtual-account salary receipts. Do not enable any money-creating API until exact schemas and evidence binding are reviewed. No live mode.

## Local configuration
Use HEPAID_TEST_SECRET_KEY in private environment only (hp_test_sk_ prefix). The client is not registered in the public API or sandbox gateway factory. A developer can call HePaidHTTP.from_env().product() to validate connectivity, but no authenticated network call has been performed yet. Do not print product data or keys in logs. Verify request currently sends an empty body; endpoint-specific contract must confirm this. Strict response envelope is based on the introduction. Tests use mocked HTTP only. HePaid webhook signatures, payout/collection provisioning, provider-side reconciliation, and actual end-to-end test payments remain pending.
