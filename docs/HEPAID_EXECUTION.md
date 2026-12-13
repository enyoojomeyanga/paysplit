# Wallet ledger execution and API candidate

This release connects authenticated HePaid inbox records to the fee-aware ledger. It does not initiate outbound transfers.

## Worker
EventWorker.migrate() creates the durable hp_event_work table. Each pending authenticated inbox event is queued once, leased for a bounded period, and processed using trusted wallet/transfer bindings plus independent provider evidence. Credit and outcome posting are transactional and idempotent; stale lease holders cannot finalize queue state. A worker crash after posting but before acknowledgment can cause repeated read/verification, not a duplicate financial posting. Transient provider failures receive bounded exponential retry; evidence disagreements, unknown bindings, wallet authority changes, refunds and unsupported event kinds enter manual review. The inbox remains an audit record; work state is stored separately. There is no review override endpoint. No transfer is sent by this worker.

For explicitly configured sandbox review only, after database migration:
```sh
python -m paysplit.hepaid_worker --sandbox-review --limit 20
```
Requires PAYSPLIT_AUTH_MODE=smtp, DATABASE_URL, HEPAID_TEST_SECRET_KEY and dedicated wallet database. Performs real read/verify requests if run with actual test credentials; may post independently confirmed test events. Do not run on production data or without reviewed environment setup. No live key accepted. No automatic scheduling or service deployment is configured.

## Explicit API integration
Inject WalletLedger and HePaidInbox with real Auth into create_app. Existing factory is unchanged and does not activate wallet mode. Dedicated database is required (legacy salary receipts and collection bindings rejected). In this mode the old incomplete legacy financial projections are removed; shared authenticated balances, destinations/rules, statements and notifications remain. New endpoints:
- GET /v1/wallet-ledger/summary
- GET /v1/wallet-ledger/receipts
- POST /v1/wallet-ledger/preview (receipt_id, fee_caps)
- POST /v1/wallet-ledger/runs (same data and revision)
- GET /v1/wallet-ledger/runs and /{run_id}
- GET /v1/wallet-ledger/transactions
- GET /v1/admin/wallet-ledger/events and /reservations
- GET /v1/admin/wallet-ledger/users/{user_id}

Preview includes gross, net, available funds, fee caps, planned/skipped allocations and revision. Revision binds the receipt, available balance, ordered rules and exact caps. Confirmation checks the revision inside the write transaction. It is optimistic, not a quote; no cap is automatically approved. A beneficiary with no authorized fee cap is skipped. A reserved beneficiary remains awaiting trusted independently resolved recipient and dispatch authorization. A transfer intent is persistent but no dispatch worker uses it yet. Current activity projections are separated from immutable journal statements. Customer data is scoped by authenticated identity; admin reads are audited and expose no event payloads or bank details.

## Remaining gates
Automatic rule authorization/scheduler integration, provider wallet provisioning, independently verified recipient setup, safe enforceable fee quote/cap strategy, durable outbound dispatch/verification, account reconciliation, KYC, full PRD admin/reporting (search, individual receipts, complete export, profile, pay-in), frontend/Figma and real sandbox testing remain incomplete. The inbox worker is deliberately conservative: mismatches are not silently retried or released; bounded retries do not imply provider-side recovery. New tests use synthetic signed events, mocked reads and SQLite/PostgreSQL, not actual network calls. Public intake and retention controls still require security review. No fee pricing or external account setup is assumed.
