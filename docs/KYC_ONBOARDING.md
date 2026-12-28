# Nigerian KYC and salary-account provisioning candidate

**Assessment provider decision (28 December 2026): Dojah only.** Dojah EasyOnboard is the primary and only active KYC provider for the current submission. Use its sandbox hosted identity and liveness flow first. The optional direct Dojah sandbox route remains an isolated test-only contingency, not the default onboarding experience. Prembly is deferred and must not be introduced into the assessment build. Smile ID is a fallback candidate only if Dojah cannot complete the required sandbox demonstration after its credentials, widget configuration, test identity and provider response contract have been checked. A friend's successful setup is a useful lead, not proof that PaySplit can activate Smile ID without its own account setup and provider access. No provider account or paid service is activated by this code change.

The goal is a repeatable, honest demonstration of the PRD workflow to testers, not public production readiness. Use provider-authorized synthetic sandbox identities only. Never enter a real BVN/NIN or upload a real person's face for this assessment. A sandbox pass is not real-world identity verification.

Sources:
- https://docs.dojah.io/api-reference/get-started/authentication
- https://docs.dojah.io/api-reference/hosted-flows-easyonboard/verification-link
- https://docs.dojah.io/api-reference/verifications/get-verification
- https://docs.dojah.io/api-reference/hosted-flows-easyonboard/flow-results-webhooks
- https://dojah.io/blog/bvn-nin-verification-nigeria

## Flow
Authenticated verified-email customer saves Nigeria country and normalized mobile phone; other countries are explicitly unsupported until regional configuration is supplied. Select BVN or NIN, never require both for initial verification. Server initiates a hosted session with the configured published sandbox widget, using the documented bvn_with_selfie or nin_with_selfie preset. Save reference and resume code, not identifier or biometric images. Customer uses the hosted link and returns to PaySplit. POST refresh obtains the authoritative record by the server-stored reference. Overall status, matching selected government ID type, government check, selfie/liveness check and matching first/last name must all pass. Missing/ambiguous data remains blocked. No callback or browser-supplied success result is trusted. Provider errors are sanitized; initiation/refresh throttled and in-flight results fenced. Reverification invalidates eligibility. This is a polling implementation; signed KYC webhook and scheduled reverification are not implemented.

DojahSandbox uses only sandbox.dojah.io, TLS verification, no redirects, raw Authorization and AppId headers. Hosted flow is configured in the dashboard; verify that its mode is sandbox and mandatory fraud checks (identity, liveness, face match and user data match) are active before use. The provider's response sample includes inconsistent verification_type examples and does not expand the government_data object; the strict mapper is a candidate contract, must be validated against actual sandbox output. It is intentionally fail-closed. No credential or real identity submitted during development.

Sandbox result retrieval can return an `entity` envelope rather than the flat
EasyOnboard record shown in the reference. The client now accepts an intact
record at the root, `entity`, or `entity.data` only when its reference exactly
matches the saved session and the record has its own verification status. It
rejects conflicting references, ambiguous records and failed outer envelopes;
it never combines partial evidence or treats outer request success as identity
approval. The existing identity, liveness and customer-name requirements remain
unchanged. Result reads have a 4 MiB cap for embedded evidence, and the server
logs fixed diagnostics or an HTTP status without provider payloads or secrets.
The observed NIN lookup also contains an inner `entity` object at
`data.government_data.data.nin.entity`. Both refresh and provisioning use the
same strict identity extractor for flat and entity-wrapped BVN/NIN records.
Missing names, failed envelopes and mixed evidence are rejected; outer fields
are never merged into the identity. A full identifier is still required for
provisioning, and the lookup response may omit or mask it. See the official
[NIN lookup](https://docs.dojah.io/api-reference/individual-verification/nigeria/lookup-nin)
and [BVN lookup](https://docs.dojah.io/api-reference/individual-verification/nigeria/lookup-bvn)
examples for the entity shape and field availability.
For local troubleshooting, `python -m paysplit.sandbox kyc-check --env-file .env`
prompts for a customer email and reports only status, name-match flags and
identifier availability. This reads the stored reference and provider result
without updating eligibility, creating a new session or exposing raw identity data.
The observed sandbox HTTP 200 with a nested entity establishes connectivity,
not the contents of the record or successful account provisioning. Reuse the
existing session with Refresh verification after upgrading; do not resubmit
real identity information. If a sandbox mock returns a different name, use an
authorized synthetic test account matching the provider's mock identity rather
than weakening name matching or altering real identity records.

## Provisioning
After approved status, explicit provisioning request independently reads KYC again, checks names and selected ID, and uses the exact unmasked verified identifier if available. Dojah lookup examples show that BVN can be masked and NIN may not be returned. In those cases provisioning remains blocked; no guessing, alternate unverified identifier, or storage of raw number. Verify the actual hosted-flow response and permitted secure handoff with provider before enabling. HePaid uses stable per-user wallet reference and idempotency key, verifies test product/organization, owner, wallet status and funding account details, then binds the one segregated provider wallet. The response contains bank details only for the authenticated owner. No customer.phone passed to HePaid to avoid personal-wallet linking. Provisioning is request-driven after KYC, not yet an automatic background job. Concurrency/revocation between network submission and local binding requires reconciliation; stable key limits duplicate remote creation but does not prove remote idempotency. No actual wallet created.

## Routes and configuration
Optional credential-mode injection of Onboarding and Provisioning into create_app. No default activation. GET /v1/onboarding, PUT /v1/onboarding/profile, POST /v1/onboarding/verification, POST /v1/onboarding/refresh, optional POST /v1/onboarding/salary-account. Configure privately:
DOJAH_SANDBOX_APP_ID
DOJAH_SANDBOX_SECRET_KEY
DOJAH_SANDBOX_WIDGET_ID
HEPAID_TEST_SECRET_KEY
HEPAID_WEBHOOK_SECRET
HEPAID_PRODUCT_ID
HEPAID_ORGANIZATION_ID

Existing authentication and financial gating remain. Actual KYC sandbox credentials, published flow, hosted session, verified provider output, secure identifier handoff, dedicated account test funding, frontend camera instructions, international flows, consent/privacy policy, global rate limits and full production controls are outstanding. KYC status is not proof of regulatory compliance or real identity. Tests use mocked provider responses and actual SQLite/PostgreSQL state, no real biometric capture.

## Optional direct sandbox alternative

See [Direct Dojah API sandbox verification](DIRECT_KYC_SANDBOX.md) for the opt-in, provider-authorized synthetic test-image flow and its explicit readiness probe. No hosted result is overridden, and wallet binding and eligibility are committed only after both direct provider checks and independently verified test-wallet creation.
