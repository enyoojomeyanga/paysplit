# API reconciliation — HePaid sandbox only

## Contract and status

This is a targeted replacement of PaySplit's incoming webhook dependency. HePaid remains the payment provider. The default when HEPAID_SYNC_MODE is absent is the original signed webhook mode; explicitly select reconciliation to remove the signing-secret requirement. No fake events are generated. All historical signed events are retained. Reconciliation mode does not register the HePaid webhook route.

Source references: supplied HePaid PDFs *List a wallet's movements*, *Get a wallet*, *Verify a transaction*, *Get a transfer*, *Create a wallet*, *Event types*, and *API reference*. They document confirmed TopUp entries, newest-first pages (1–100), net wallet movements, verification with a fresh key, transfer status reads, test-key isolation and fees. The existing application already validates wallet ownership, customer external ID, product/organization, Test mode, NGN, wallet linkage, fees, and unique receipt/pay-cycle records.

**Provider acceptance still required:** the exact real wallet-funded verification result (including source=Wallet, feePaidBy, the statement fee and net amount), account permissions, provider funding and KYC completion have not yet been observed. Unexpected shapes are held for review; do not weaken matching to make a demo pass. An API verification POST can update HePaid's own ledger; it is not just a read. Never use a real bank transfer or a provider-internal wallet credit as a substitute for the sanctioned Monnify simulator bank funding. Confirm sandbox cost and authority before funding.

No live mode, external beneficiary dispatch, invented balances, or synthetic signed events. The adapter has no approved enforceable payout fee ceiling; polling does not resolve that separate limitation. FR-32 calls for the provider event flow; document the architectural substitution for the assessment and obtain project-lead acceptance.

## Design

* Scope is checked through GET /product before each run. Only persisted PaySplit wallet bindings are scanned; provider list-all accounts is unnecessary.
* Each new TopUp is durably stored as a candidate. Its reference is verified with POST /transactions/{reference}/verify using a fresh verification idempotency key. The payment's scope, successful bank transfer, explicit Wallet source, wallet ID, exact fees, net amount and no refund must match. The movement ID is distinct from the provider transaction ID.
* Credit posting and normalized API evidence commit in one database transaction through the existing ledger. Uniqueness on provider transaction ID/reference prevents double credit even across the two modes; no synthetic inbox event is inserted.
* PostgreSQL/SQLite transaction locks and a single durable fenced worker lease protect state. Bounded calls, per-wallet checkpoints, full repeated scans, head/total checks and candidate deduplication address offset pagination and restarts. Because the provider does not document snapshot pagination, a changing statement can require additional scans. A page is never treated as complete after a failed call. Persisted candidates are rechecked on retry; an inconsistent movement is quarantined by the wallet review state.
* Unknown movements (including unsupported credits/corrections and unexplained withdrawals) are held. A wallet must complete its scan with current ownership, valid fees, and provider available + inTransit matching the sum of local salary, reserved and goal balances. A verified receipt is not authorization to split before that gate. Manual and automatic new executions require a successful scan within 15 minutes. A fresh complete scan resumes waiting allocations only after the gate.
* Historical payments are imported for accounting, but the reconciliation activation timestamp and existing prospective consent timestamp block automatic historical replay. A manual split still requires a fresh, reconciled wallet and user authorization.
* Known persisted submitted/uncertain transfer intents and successful transfers are queried by reference, never resubmitted. Pending retains reserves, verified success/failure/reversal use existing journal transitions. Provider identity, amount, source, exact recipient, fee cap and previously observed fee are checked. Never-submitted blocked-fee intents are not treated as provider payments. Repeated checks monitor late reversal, but the current small-volume worker is not a high-volume production reconciliation system.
* The worker uses a low per-run request limit (60 default), sequential requests spaced by one second, per-wallet retry backoff/jitter, and bounded work. A network failure is not a payment failure. Unexpected financial evidence is reviewed instead of guessed. Provider API quotas are shared with other application operations.
* Administrator-only GET /v1/admin/wallet-ledger/reconciliation shows aggregate worker state and per-wallet checkpoint, reason, and last success. POST /v1/admin/wallet-ledger/reconciliation/{user_id} queues/expedites a retry; it does not directly call a provider or force settlement. Repeated requests are throttled. The existing frontend is unchanged.

## Local setup (Windows PowerShell)

After the change is merged and your branch is up to date, from the existing project directory:

1. Open the existing private .env using `notepad .env`. Add or replace the following lines (one occurrence of each). Keep all your configured DB, SMTP, HePaid IDs/test key and Dojah settings. Never send or commit the populated .env.

   ```env
   HEPAID_SYNC_MODE=reconciliation
   HEPAID_POLL_INTERVAL_SECONDS=30
   HEPAID_REQUEST_TIMEOUT_SECONDS=30
   HEPAID_POLL_PAGE_SIZE=25
   HEPAID_POLL_REQUEST_LIMIT=60
   HEPAID_WEBHOOK_SECRET=
   ```

2. Check private configuration and HePaid scope (one product GET, no fund movement):

   ```powershell
   .\.venv\Scripts\python.exe -m paysplit.preflight --env-file .env --hepaid-read
   ```

   Expected: `TEST_PRODUCT_SCOPE_VERIFIED` and `NOT_REQUIRED_API_RECONCILIATION` for webhook. This confirms product scope, not a funded-wallet flow.

3. Apply the additive schema migrations to the **dedicated test database only**:

   ```powershell
   .\.venv\Scripts\python.exe -m paysplit.sandbox migrate --env-file .env
   .\.venv\Scripts\python.exe -m paysplit.preflight --env-file .env --database
   ```

   Expected: `CONNECTED_SCHEMA_PRESENT`. The base schema version remains 1; new reconciliation tables are separately checked. No previous tables or rows are intentionally removed. Do not point at a live database; verified TLS is required.

4. Start the app in one terminal:

   ```powershell
   .\.venv\Scripts\python.exe -m paysplit.sandbox serve --env-file .env
   ```

   Open http://127.0.0.1:8000. /health should report sync_mode=reconciliation; it is an application health check, not payment readiness.

5. In a second terminal (same project directory), run one bounded pass:

   ```powershell
   .\.venv\Scripts\python.exe -m paysplit.hepaid_polling --env-file .env --once
   ```

   A complete pass with wallets=0 is normal before eligible wallet provisioning; it does not prove credit processing. An incomplete pass can indicate a legitimate multi-page statement, budget exhaustion, a temporary failure or financial review. Check the administrator API and do not bypass review. Only an independently verified test credit, ledger match and allocation demonstrates the flow.

6. For a local demonstration, run the independent worker continuously. Ctrl+C stops it.

   ```powershell
   .\.venv\Scripts\python.exe -m paysplit.hepaid_polling --env-file .env --loop --send-notices
   ```

   The worker sleeps 30 seconds between passes by default, plus the time spent processing. Email delivery is explicit; omit --send-notices to process without email. Enable automatic split consent, provision the verified user, and fund the exact provider test account through the authorized simulator. Check each receipt and run against the independent provider record. Do not supply real money, real identity data or provider keys to an AI or logs.

## Hosted operation

The Blueprint specifies reconciliation mode and no mandatory webhook secret. If you already imported the Blueprint, set HEPAID_SYNC_MODE=reconciliation in the existing hosted service's Environment settings; do not create a duplicate service. Keep the existing invite allowlist, public-sandbox acknowledgement, verified TLS database URL and other credentials. A Windows CA path cannot be copied verbatim to Linux. Apply the migration from the local laptop before deployment. The free Render web process may sleep; it is intentionally not responsible for recurring financial processing.

The optional GitHub Actions workflow is gated off by default. Only after local funding and reconciliation acceptance:
- Create a repository environment named paysplit-sandbox, restrict deployment branches to main and limit access to approved maintainers. Do not enable a scheduler if the repo or test-key policy disallows it. Set environment secrets DATABASE_URL (Linux verified TLS), HEPAID_TEST_SECRET_KEY, HEPAID_PRODUCT_ID and HEPAID_ORGANIZATION_ID. For notices also configure SMTP_HOST, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD and SMTP_FROM; use TLS and approve the sending recipients. No Dojah secret is needed for the independent worker.
- The repository variable PAYSPLIT_RECONCILIATION_ENABLED must explicitly equal 1. Only turn it on after confirming the available GitHub usage allowance and permission to run unattended. PAYSPLIT_SEND_SANDBOX_NOTICES=1 additionally enables SMTP delivery; otherwise notice delivery remains separate.
- Use the Actions workflow's manual dispatch from main to validate one bounded pass before relying on the five-minute scheduled trigger. GitHub schedule may be delayed or skipped. Render Cron is a paid alternative. A scheduler failure or 15-minute stale checkpoint blocks new splits; no always-on or production SLA is implied.

For rollback, stop the scheduler first. Restore the old configuration only if a genuine HePaid secret exists; never set a dummy secret or disable signature checks. Keep audit tables and financial evidence, and reconcile existing records before reactivating a different delivery mechanism. Do not drop data as a rollback strategy.

## Verification

New tests use synthetic provider responses and actual SQLite/PostgreSQL persistence, including duplicate payments, fee attribution, wrong provider scope, wrong ownership, timeouts, pagination and head insert, budget recovery, outdated checkpoints, historical credits, transfer reversal, no fake events, admin access and cross-mode deduplication. CI PostgreSQL and browser tests must pass separately. Actual Dojah completion, test-wallet provision, real funding, outgoing dispatch authorization, and hosted scheduling remain external acceptance gates. No frontend fidelity changes are included.
