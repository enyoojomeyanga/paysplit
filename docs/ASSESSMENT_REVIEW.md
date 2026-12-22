# PaySplit assessment review · 22 December 2026

This review covers the Nigerian full-stack assessment on kyc/dojah-hosted-prefill at 4195d29 and the split interface changes shipped alongside this report. It compares PaySplit PRD v1.2, the project scope and the role brief with selected source files, repository documentation and reported local checks. It is a source review, not a certification or a full system test. The older RELEASE_READINESS.md predates rule review and API reconciliation.

## Decision

Continue using Dojah for existing sandbox work. Keep restricted actions locked. The direct BVN sample returned the expected number for John Adamu. The NIN sample matched John Musa without the complete number. The isolated hosted BVN probe had no usable initial record. None of those responses proves a completed, matched identity and liveness result. Do not derive an approval from lookup data, ask reviewers for personal biometrics, or seed eligibility in the deployed app.

PostgreSQL schema presence, Brevo authentication and the HePaid test product scope passed individual checks on the developer laptop. No evidence yet establishes mail delivery, externally funded balances, completed payouts or a working deployment. The project scope requires real free sandbox integrations, test identities and no real funds. The synthetic local preview and browser fixtures are development aids only.

## Requirement review

Each row states the observed coverage or known limitation and the next acceptance check. “Present” means code or documented behavior exists. It does not imply a passing end-to-end test.

| FR | Finding | Next check or missing behavior |
|---|---|---|
| 01 | Partial · Registration and email verification routes | Deliver a code and exercise expiry, resend and duplicate signup |
| 02 | Present · Dashboard links to incomplete onboarding | Resume after sign-out with a partially completed profile |
| 03 | Present · Nigerian country and phone handling | Confirm validation and persistence, document the Nigeria-only scope |
| 04 | Blocked · Hosted and direct Dojah adapters | Complete provider-backed synthetic liveness and match the chosen ID |
| 05 | Partial · Provider and local statuses are distinct | Check pending, re-verification, retries and abandoned flows |
| 06 | Present · Backend eligibility checks | Prove denied execution before KYC, including direct API calls |
| 07 | Blocked · Wallet creation requires usable identity data | Confirm test wallet owner, funding details and retry behavior |
| 08 | Partial · Preferences calculate both estimates in WAT. This change labels salary on Overview and split date in Split rules | Confirm overdue salary wording, month-end rollover and no execution on date alone |
| 09 | Present · Wallet creation already supports Save and create rule | Test targets, archive restrictions and destination preselection |
| 10 | Partial · Wallet balances, progress, activity and linked state | Check complete linked rule and transaction navigation |
| 11 | Conditional · Wallet return remains unavailable | Resolve provider support before exposing any transfer control |
| 12 | Partial · Draft beneficiaries and explicit confirmation | Validate bank selection and the private provider lookup path |
| 13 | Partial · Masked recipient, linked state and activity | Verify edits invalidate prior consent and historical receipts stay accessible |
| 14 | Present · Named rule builder with destination preselection | Exercise wallet and beneficiary creation paths |
| 15 | Present · Fixed amounts, percentages and priority | Verify tied priorities, rounding and gross salary basis |
| 16 | Partial · Review and explicit confirmation already exist. This change displays destination category | Verify stale revisions and activation restrictions with two sessions |
| 17 | Partial · All, active and inactive filters | Distinguish paused from draft, verify deletion and preserved history |
| 18 | Blocked for external settlement · Manual review and scheduled execution logic exist. The manual screen replaces old previews and shows the submitted result | Demonstrate real sandbox funding, worker scheduling, fee authorization and payout |
| 19 | Present · Ledger checks available funds and reports skipped allocations | Reconcile partial allocation, insufficient balance and actual fees |
| 20 | Partial · Run now lists pay cycles and opens results, priorities, actuals, totals and skip reasons | Add historical remainder, direct receipt links and immutable destination labels. Latest names and snapshot times are displayed where available |
| 21 | Partial · Overview shows balances, allocation totals and recent activity | Validate period summaries against ledger and Figma |
| 22 | Partial · Transaction search, filters and statements | Check pagination, time zones and provider reversals |
| 23 | Present · Detail and PDF receipt routes | Verify ownership, recorded amounts and downloaded documents |
| 24 | Partial · Preferences and notification queue | Deliver mandatory notices and validate optional reminders with worker running |
| 25 | Partial · Password, salary preferences and profile controls | Define protected profile edits, re-verification and closure |
| 26 | Partial · Authenticated endpoints and scoped reports | Review invitation policy, retention, rate limits and HTTPS before public access |
| 27 | Present · Double-entry accounting and reservations | Independently reconcile posted journals and provider totals |
| 28 | Partial · Reconciliation and duplicate protections | Test interrupted payouts, timeout recovery and reversals externally |
| 29 | Present · Admin auth is separate from customer access | Test password reset delivery and permission boundaries |
| 30 | Partial · Admin user search and account context | Check details, totals, pagination and audit records |
| 31 | Partial · Salary receipt and configuration reporting | Trace a real sandbox receipt to destinations and execution |
| 32 | Blocked · Guided admin pay-in preparation exists | Verify external funding and reconciliation. Prepared requests do not establish payment |
| 33 | Present · Admin profile and password settings | Check reauthentication, changes and session revocation |

## Release order

1. Validate registration through delivered sandbox mail and deny unverified financial actions. Confirm the deployed reviewer environment is restricted. Confirm stable SMTP egress if Brevo address restrictions remain enabled.
2. Obtain provider-supported synthetic liveness and a matched identity. Verify HePaid ownership, then confirm a real sandbox salary credit via reconciliation. Do not dispatch payouts without validated fees, resolved recipients and source-wallet authority.
3. Run the worker on a schedule and prove duplicate protection, failure recovery, statements, notifications and admin traceability. Keep provider-specific code isolated from the allocation engine.
4. Validate Figma parity, keyboard and mobile use, accessibility, loading and failure states. Test PostgreSQL concurrency, ledger invariants and recovery. Review logs for sensitive data. Confirm instrumentation, operational ownership and release thresholds.
5. Deliver a free hosted URL, repository and setup guide, tool-choice justification, private reviewer instructions and a 3–5 minute walkthrough. Clearly identify outstanding acceptance gaps.

## Evidence and checks

Reviewed web/app.js, paysplit/api.py, configuration.py, hepaid_api.py, hepaid_ledger.py, wallet_reporting.py, onboarding.py, provisioning.py and the release, reconciliation, notification, rule review and payout documents. This update makes no database migrations or provider calls.

- Run `node --check web/app.js` and `node tests/split_flow.cjs` for syntax and isolated interaction checks.
- With Playwright and Chromium installed, run `python browser_checks/split_flow.py` for synthetic browser checks at 375 and 1366 pixels.
- Run the full repository suite and PostgreSQL integration tests on a disposable database before release. A simulated lost response tests the UI only. Always reconcile ambiguous provider outcomes before retrying.
