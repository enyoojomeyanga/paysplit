# Financial notifications, account settings and guided sandbox pay-ins

FR-24/25/32/33 partial implementation. No actual external requests or mail sent during development.

## Email queue
NotificationDelivery discovers existing committed in-app events and deduplicates on user/event/reference. Verification outcomes, confirmed salary, successful beneficiary transfer, failed transfer and reversal notices are prepared from authoritative state. Successful payment notices include amount, fee and a receipt reference; the downloadable PDF remains available through authenticated reporting, not an attachment. An obsolete success notice is suppressed if current status is not successful. Optional previous-month WAT salary-cycle summaries honor the reminder preference. Mandatory transactional notices are not suppressed by it. Existing email verification, reset and login notices retain their separate path. Only verified active customer accounts receive financial notices. No bank or identity numbers in messages. Financial amounts remain sensitive; configure authorized sandbox recipients only.

Explicit command after reviewed sandbox configuration/migrations:
```sh
python -m paysplit.notification_delivery --sandbox-notices --limit 20
```
Requires wallet-mode PostgreSQL and TLS SMTP configuration. SMTP acceptance is not inbox delivery. A claim is committed before sending; crashes/timeouts can leave unknown delivery, which goes to manual review instead of automatic duplicate sending. Stable message ID is not a guarantee of exactly-once SMTP. No automatic scheduling, resend/review action, historical backfill policy, or delivery telemetry beyond queue status is configured.

## Guided administrator pay-in
The HePaid Webhooks guide describes funding a test wallet's Wema account (035) through Monnify Bank Simulator. No supported simulator initiation endpoint was supplied. POST /v1/admin/wallet-ledger/payins (user_id, request_id, amount_minor) verifies active admin, eligible bound user, active rules, test wallet ownership and a single Wema Monnify funding number; persists the requested amount, admin and creation time and displays estimated rule amounts and simulator instructions. It does not send a payment. GET same route lists the requesting admin's records. PUT /v1/admin/wallet-ledger/payins/{request_id}/receipt (provider_reference) links an independently posted receipt matching user, gross amount and confirmation time, unique per request. It does not alter balances or prove simulator request causation; the admin must supply the exact provider reference from their simulator result. Only the existing signed event pipeline may credit funds and normal authorized scheduling may allocate. Never use real banking apps or manually inject receipts. The actual simulator funding and delivery remain untested; automated in-app initiation is not implemented.

## Account settings
PUT /v1/settings/password requires current password and confirmation, applies existing hashing/throttling, and revokes all sessions. GET/PUT /v1/admin/profile supports first/last name and Nigerian phone with current-password reauthentication on updates, audited. Customer verified identity name changes are deliberately not enabled without reverification policy. Account closure and sensitive customer profile changes remain pending.

## Remaining
These are backend routes; new admin pay-in, mail review and profile UI are not yet connected. No actual SMTP mail, Dojah session, provider funding, or outbound transfer was performed. The branch is based on the previously merged PR #13, so combined CI with PR #14 still needs validation after merge. Full email coverage, automatic scheduler deployment, verified provider fee cap, sandbox credentials, Figma and live deployment remain open.