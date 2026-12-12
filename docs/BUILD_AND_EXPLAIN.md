# v0.5.0 — Build and Explain

## Phase 12A: Admin boundary (FR-29–31, partial)
Separate administrator table and token map. Customer tokens cannot access admin routes and admin tokens do not authenticate customer routes. A trusted operator provisions an administrator outside HTTP. Admin status is rechecked inside the same transaction as the audit record and report. No endpoint grants privileges or triggers a pay-in. This models authorization but does not supply real authentication, password resets or profile management.

Parameters: `admin_tokens` maps a secret bearer token (32+ ASCII non-space characters) to a local admin ID. `active` is a DB-enforced boolean. `user_id` and `run_id` select read-only records; they are never credentials. `limit` 1–100 and `offset` 0–100000 bound paginated reads. `search` <=100 chars uses bound parameters. Audit actor, action and target are server-selected. Defend why an admin role should not bypass KYC or accounting controls.

## Phase 12B: Financial visibility (FR-20–23, partial)
Read models are projections of authoritative records, not new balances. `reporting_activity` combines salary records and allocation snapshots. `requested_minor` describes an instruction; `actual_minor` is zero until successful. `status`, `kind`, `cycle`, `search` and pagination filter own records. Summary derives balances from sealed entries and counts external settlement separately from internal wallet allocations. Use a read transaction to avoid mixing snapshots. Defend why an internal allocation is not new income.

## Phase 12C: Receipts and statements (FR-23, partial)
Receipt available only for a successful activity; unauthorized reference returns 404; pending returns 409. Statement traverses sealed entries belonging to the authenticated user. A credit increases a user liability balance and debit decreases it. Opening + signed entries = closing for each account. Start/end inclusive UTC recording dates; reject invalid periods and date-filtering of undated legacy records. All-history includes undated entries. ReportLab 4.4.9 renders plain A4 PDFs; standard library csv generates CSV. PDF receipt activity date is creation, not provider settlement. All exports use integer kobo; CSV text fields have spreadsheet formula mitigation. Sensitive HTTP responses use no-store. Defend why the user-facing statement is a subset of the complete double-entry journal.

## Phase 12D: Audit and notifications (FR-24,26, partial)
Database triggers persist metadata, selected audit events and notifications atomically with the financial change. Unique(user_id,event,reference) prevents duplicate alerts for the same logical event; read_at is set once with an owner-scoped update. Salary, split terminal, payout status, insufficient-funds and fixture eligibility events covered. A transaction rollback also rolls back alerts. Audit rows and clock metadata are immutable under ordinary database writes. No email transport, preferences, full auth logs, retry/upcoming notices, rejected-attempt log or compliance-grade retention. No secret/provider payload is written by these triggers. Defend why an email outage should not cause a second payout, and how a separate delivery outbox would help.

## Phase 12E: User data export (scope privacy, partial)
GET /v1/me/export exports currently implemented own user data, statement, notification and configuration from one snapshot. Activity limit 10000, reject oversized export instead of silently truncating. Other collections need production size limits; this is not a complete legal data portability implementation. Defend ownership checks and the danger of exposing provider idempotency keys or credentials.

## Personal mastery log
For each phase independently record: problem, inputs/types/origins, invariants, alternate solutions and trade-offs, exact file/function, one success trace, one failure trace, test command/output, reconstruction and unresolved gaps. Suggested gate: explain all critical money/security invariants accurately and reconstruct a small report query without copying. Passing automated tests does not certify personal mastery.

## Open decisions
Real authentication and admin RBAC; provider pay-in workflow (FR-32); admin password reset/settings (FR-29/33); real email, user preferences, provider dates, fees and reversals; PostgreSQL migration, production privacy, performance and deployment; Figma and official OpenAPI. These are not claimed complete.
