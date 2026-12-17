# PaySplit v1.2 — release readiness register

Basis: original PaySplit PRD v1.2 and PaySplit-v1.2-PRD-Implementation-Control acceptance scenario groups. This is a requirement-level audit of the code candidate after PR #15, not a sign-off on every acceptance criterion. Previous CI success proves the tested paths, not external service operation. All rows remain subject to integrated validation.

Legend: **Built** = substantive local implementation with regression coverage, full acceptance still unverified; **Partial** = missing product behavior or acceptance evidence; **Blocked** = external prerequisite prevents actual completion; **Conditional** = should-have dependent on approved capability.

| Requirement | Status | Implementation / test evidence | Remaining acceptance gap |
|---|---|---|---|
| FR-01 Registration and email verification | Partial | auth.py, auth_api.py; auth tests | Actual SMTP delivery and full browser journey |
| FR-02 Dashboard and onboarding | Partial | api.py, hepaid_api.py, onboarding.py, web/app.js | End-to-end session/onboarding UX |
| FR-03 Profile and country | Built | onboarding.py; test_onboarding.py | Supported Nigeria only; broader regional policy |
| FR-04 Regional identity and liveness | Blocked | dojah.py, onboarding.py; synthetic provider tests | Published sandbox widget, actual result contract and liveness evidence |
| FR-05 Verification status | Built | onboarding.py; test_onboarding.py | Real result mapping, expiry and retry UX |
| FR-06 Financial eligibility | Built | store.py, hepaid_ledger.py, authorizations; tests | Integrated authorization and negative paths |
| FR-07 Dedicated salary account | Blocked | provisioning.py, hepaid_http.py; test_onboarding.py | Verified unmasked identifier handoff, actual funded wallet ownership |
| FR-08 Expected salary date | Built | configuration.py, domain.py; ledger tests | Browser date display and no-event scenario |
| FR-09 Wallet management | Partial | configuration.py, web/app.js | Save-and-create-rule shortcut and complete UI review |
| FR-10 Wallet details/activity | Built | configuration.py; ledger tests | Full activity and UX acceptance |
| FR-11 Wallet return | Conditional | No wallet-mode return endpoint | Confirm provider/custody interpretation and approved scope |
| FR-12 Beneficiary management | Partial | configuration.py, hepaid_authorizations.py | Trusted name enquiry workflow and bank directory UI; no guessed recipient |
| FR-13 Beneficiary details | Partial | configuration.py, wallet_reporting.py | Critical edit/revalidation and linked rule/receipt UX |
| FR-14 Create rule | Partial | store.py, api.py; domain tests | Rule display name and preselect/review UI |
| FR-15 Allocation and priority | Built | domain.py, hepaid_ledger.py; ledger tests | Integrated edit and ordering UX |
| FR-16 Review/activate rule | Partial | store.py, hepaid_authorizations.py | Separate explicit rule review and activation flow |
| FR-17 Manage rules | Partial | api.py, configuration.py, web/app.js | Distinct paused/draft, deletion/history and filters |
| FR-18 Automatic/manual split | Blocked | hepaid_authorizations.py, hepaid_outbound.py, hepaid_worker.py | Real funding, real outbound transfer fee ceiling, worker deployment |
| FR-19 Insufficient funds and remainder | Built | hepaid_ledger.py; fee and priority tests | Actual provider fee validation |
| FR-20 Execution history/details | Partial | hepaid_ledger.py, wallet_reporting.py | Dedicated run list/detail UX, old snapshots incomplete |
| FR-21 Dashboard | Partial | hepaid_api.py, web/app.js | Period totals, recent transactions and complete integrated dashboard |
| FR-22 Transaction history | Partial | wallet_reporting.py; ledger tests | Separate fees/refunds/return activity and actual provider events |
| FR-23 Transaction details/receipts | Built | wallet_reporting.py, reporting.py; ledger tests | Actual settlement times, PDF visual and browser download checks |
| FR-24 Notification preferences | Partial | notification_delivery.py, mailer.py, configuration.py | SMTP delivery and optional scheduled operation; receipt email links to authenticated record |
| FR-25 Profile/settings | Partial | settings.py, onboarding.py, configuration.py | Sensitive customer name/phone change reverification and closure policy |
| FR-26 Access controls | Built | auth.py, API principals and scoped reports | Security review, failed-access audit, retention, rate controls, public HTTPS |
| FR-27 Double-entry ledger | Built | store.py, schema_postgres.sql, hepaid_ledger.py | Independent provider reconciliation, refund and conditional return |
| FR-28 Duplicate execution and failure | Partial | hepaid_worker.py, hepaid_outbound.py; event/ledger tests | Actual provider idempotency and ambiguous outcome reconciliation; no external dispatch enabled |
| FR-29 Admin authentication | Built | auth.py, auth_cli.py, auth_api.py; auth tests | Actual email and browser admin journey |
| FR-30 Platform users/details | Partial | hepaid_api.py, operations_api.py | Full admin user detail/search and integrated UX |
| FR-31 Salary transactions/configuration | Partial | wallet_reporting.py, hepaid_api.py | Full provider reference/time and reporting UX |
| FR-32 Initiate/review salary pay-ins | Blocked | admin_payins.py, operations_api.py; test_notification_operations.py | Monnify simulator access, actual provider webhook and verified credit; preparation is not payment initiation |
| FR-33 Admin profile/settings | Built | settings.py, operations_api.py; notification operations tests | Browser acceptance and secure reset delivery |

## Critical release gates

- No external HePaid payout until documented enforceable fee maximum or verified provider fee configuration, recipient resolution, source-wallet authority and test execution are established. Synthetic transport is not external proof.
- Actual Dojah BVN or NIN plus liveness must pass a real sandbox flow. Masked IDs must not be reconstructed. Confirm secure identifier handoff to HePaid.
- Monnify simulator must fund the test Wema wallet account and deliver a real signed HePaid event, then verify the exact provider transaction and demonstrate one ledger posting.
- Configure TLS SMTP and verified sandbox recipients, demonstrate verification/reset and financial emails.
- Obtain authoritative Figma and canonical API references; compare all screens and verify responsive/accessibility/security behavior. Current green/neutral styling is provisional.
- Run combined fresh PostgreSQL migration, unit/integration, browser interaction and full regression tests. CI results are not production readiness.
- Free-tier hosting suitability, database availability, HTTPS ingress, scheduler uptime, retention, monitoring, provider cost limits and secret handling need explicit validation. No hosting chosen or created here.
- Complete PRD sections 4, 6–15: success metric instrumentation, all journey steps, business rules, nonfunctional criteria, dependencies/risks, unresolved decisions and independent Definition of Done verification. No invented numerical acceptance thresholds.

## Delivery evidence
PR #1–#15 are merged with their branch checks passing. This candidate adds UI and startup integration. Record its combined CI results before merge. Keep the PR links and CI logs as evidence; do not add unexecuted scenarios to passed-test counts. Actual third-party credentials and payments are not configured. Submission still requires a verified live test URL, demo recording, repository and tool-choice reasoning.

## Reconciliation-mode amendment

The API reconciliation candidate replaces the mandatory incoming webhook delivery
with independently verified provider wallet statements and transaction queries.
See [API reconciliation](API_RECONCILIATION.md). FR-18 and FR-32 remain subject
to genuine simulator funding and sandbox acceptance; FR-32's reference to the
provider event flow requires documenting the substitution. Real external
dispatch is still blocked by unverified fee/authority requirements. The new
worker has no provider dispatch call. Existing visual assets are unchanged.
