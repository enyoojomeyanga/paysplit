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


## Transfer and webhook contract update
The supplied Create/Get/List Transfer, Get Balances, List Banks, Resolve Bank Account and Webhooks references establish the remaining shared wire contracts.

- GET /balances returns per-currency available and in-transit minor units. GET /banks?currency=NGN and GET /banks/resolve?currency=NGN&bankCode=...&accountNumber=... support beneficiary validation; some gateway enquiries may cost money. Never run unbounded or real-account lookups.
- POST /transfers accepts a stable reference, amount, currency, resolved recipient, narration and optional sourceWallet. The client verifies the returned reference, amount, recipient, source wallet, fee and test mode. GET /transfers/{reference} and paginated GET /transfers support investigation. The low-level transport does not enforce application ownership or reserve funds, and must not be called by customer routes.
- Pending and Processing are unresolved. Succeeded, Failed and Reversed are distinct. Fee is additional to principal; a failure refunds both, a bank reversal refunds only principal. Existing local ledger does not yet implement those fee/reversal semantics, so no automatic external dispatch or posting is enabled.
- HePaid-Signature is HMAC-SHA256 over timestamp + "." + raw body using the complete whsec_ secret. Check constant-time equality and a five-minute tolerance. Header event ID/type must match body. Test mode only. HePaid retries with the same event ID and fresh timestamp; durable inbox prevents duplicates and conflicting payload replacement.
- The optional /v1/hepaid/webhooks route is explicitly injected with a dedicated inbox and real credential mode; disabled by the default factory. It acknowledges valid deliveries only after committing an inbox record. Ping and unrelated events keep metadata only; known financial events retain canonical JSON privately as pending_review, not completed or posted. No processor or production retention/purge policy is implemented. This stored data may contain PII: keep the database restricted, encrypted at rest and out of logs; do not enable public intake until retention and processing controls are completed.
- The provider requires a 2xx within ten seconds; the intake does not make network calls. Hosted deployment latency/locking must still be tested.
- Webhook guide p. 5 documents Monnify Bank Simulator funding of a test wallet's Wema account (035) to produce wallet.credited. This is not yet verified for standalone virtual-account funding. The separate Event types page has the exact event-specific payload examples; obtain that page before mapping events to balances.
- Need explicit operating-model decision: provider segregated wallet versus organization collection balance. Do not mix both models, assume fee-free transactions, or change custody semantics silently. Existing PRD assessment scope and free-only requirements still apply. Use only test credentials, authorized sandbox recipient data and gateway sandbox simulator.

Tests mock HTTP and use disposable SQLite/PostgreSQL databases. No actual gateway requests, BVN/NIN submission, transfer, wallet funding, signed provider delivery or live deployment has occurred. 


## Event types review and independent evidence
The nine-page Event types PDF establishes the outer event structure, named nested objects for wallet/virtual-account credits, direct transfer object for transfer events, fee attribution and reversal semantics. Its expandable sample payloads were printed collapsed, so fields are taken from the previously supplied endpoint response examples and the documented event descriptions. Actual sandbox payload compatibility remains unverified.

The read-only evidence module validates persisted signed events against fresh transaction verification and current account/transfer records. The trusted caller must supply an expected provider account/owner/product/organization binding or an immutable transfer intent; neither is inferred from a customer request or a webhook. Missing or mismatching evidence is rejected. Incoming credits require successful bank transfer, matching account ID, zero refunded amount, matching exact gross/fee/time and correct product/mode/currency. Wallet funding requires explicit fee payer and a currently unlinked or ended/declined wallet; active or uncertain linkage is held for investigation. Transfer review checks exact amount, recipient, source, fee and provider identity; a late success notification with a current Reversed status reports the reversal, never re-settles. Other status conflicts need review.

Money arithmetic is exact integer minor units:
- Virtual account: credited amount = amountPaid - fee.
- Wallet recipient-paid: amountPaid - fee; organization-paid: amountPaid credited, fee separately charged to organization.
- Transfer failure: principal + fee returned. Reversal: principal returned, fee retained. These are amounts of the documented provider movements, not instructions to repeat them. A posting worker would have to compare prior ledger state and write compensating entries once, atomically.
- Wallet credits made through the credit API and personal-wallet moves do not generate wallet.credited; do not simulate this event. Wallet authority changes and refund success now enter the pending review inbox.

The review operation never mutates the inbox or ledger. No automatic dispatch, recovery worker or accounting migration is included. Actual immutable binding persistence, fee-reservation policy, reversal journals, authorization and end-to-end sandbox validation remain outstanding. Existing inbox payloads may contain PII and require retention/access controls before deployment.

Major decision: recommend one segregated provider wallet per PaySplit customer, with internal salary and goal sub-ledgers and no personal-wallet linking; virtual accounts instead credit the organization's balance. This choice requires approval and confirmation that the assessment permits wallet funding account details as its salary collection account. Fee handling (allocate net received; show fees transparently; reserve payout amount plus authorized fees) likewise needs agreement before changing financial posting behavior. No paid lookup or real-world money activity has been executed.
