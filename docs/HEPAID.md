# HePaid contract review

Source: user-supplied HePaid Get started documentation. The full developer portal/API reference could not be retrieved independently. Do not treat the following as a completed vendor integration.

## Confirmed by supplied text
- Test base: https://hepaid-be-dev-14573850302.europe-west1.run.app/v1
- POST /transactions creates a payment and returns checkoutUrl.
- Hosted test checkout: https://hepaid-checkout-dev-14573850302.europe-west1.run.app/pay/{token}.
- POST /transactions/{reference}/verify verifies payment.
- Succeeded and Failed are provider terminal outcomes; payment.succeeded and payment.failed are signed webhook events.
- Amounts are integer minor units. Example 500000 kobo = NGN 5000.
- Test keys use hp_test_ prefix. Full authentication scheme and public/secret grammar not provided.
- Production and staging are described as not deployed in the supplied text. No live URL is configured in code.
- Callback query parameters are not evidence of settlement. A signed event and independent provider verification are necessary for posting.

## Gap against PaySplit PRD
Checkout may support bank transfer as a payment method, but no documentation supplied establishes dedicated persistent salary collection accounts, beneficiary bank lookup, outbound payouts, external statement retrieval, or a salary-specific sandbox pay-in trigger. Do not substitute checkout/refunds for these requirements. If HePaid does not offer the missing capabilities, a supplementary provider or provider change needs approval.

## Next contract material required
API Reference/Quickstart snippets for authentication header, POST /transactions request and response, POST /transactions/{reference}/verify request and response, webhook signature header/algorithm/raw-body/timestamp/event ID and payload samples; list of virtual account, payouts, and statement endpoints if any. Redact credentials and personal data.

The new module only validates documented sandbox routes, reference safety, checkout host, integer amount and terminal-status names. It does not issue network requests, provision accounts, settle funds or implement the SandboxGateway protocol. The strict checkout token/reference character sets are provisional local restrictions; adjust only after the complete wire contract is known. No test key is needed until actual authenticated requests can be implemented.
