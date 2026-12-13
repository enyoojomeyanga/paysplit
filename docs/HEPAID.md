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


## Endpoint reference update — 19 additional PDFs
Implemented transport methods for checkout creation, virtual account creation/retrieval/list/credits, wallet creation/retrieval/list/movements and wallet-credit retrieval/list. Use caller-owned stable idempotency keys for creations; a returned account is checked for Test mode, NGN, exact reference, external customer identity, Active status and valid funding numbers. A created checkout remains Pending and must not be booked as salary. These methods are not wired to public routes, and all tests use mock HTTP.

Operating-model decision still pending: a standalone virtual account credits the organization balance, whereas a HePaid wallet segregates the customer's balance and supplies funding details. Only one open wallet per customer/currency is allowed; PaySplit purpose wallets therefore need internal sub-ledger accounting. Passing customer.phone when creating a provider wallet can invite the customer to link it to their HePaid app, after which only the customer can withdraw. The adapter deliberately omits this optional field; do not assume withdrawal authority without checking provider state. Top-up fee rules may reduce available balance, including fallback to recipient-paid fees. Wallet withdrawals include fees and returned/reversed withdrawals have distinct semantics. No change to financial posting, provider custody choice or fee policy has been made.

Remaining required reference pages: Get balances, List banks, Resolve a bank account, Create a transfer, Get a transfer, List transfers, plus webhook signature and event-delivery docs and sandbox virtual-account funding procedure. Wallet credits are documented as immediate internal movements, not proven to trigger the required incoming salary event. Do not substitute a hosted checkout or synchronous wallet credit for that test flow. Destructive account closure, identity updates, batch transfers and actual wallet credits are not implemented. Some PDF cURL examples are clipped; routes use the full endpoint heading. No real identity, credentials or payments were used.
