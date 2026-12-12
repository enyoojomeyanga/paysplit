# PaySplit v0.5.0 — Administration and Reporting

Cumulative local-development release. Synthetic funds and credentials only. **Do not expose publicly.** Real authentication, KYC, provider sandboxes, email delivery and hosted deployment are not implemented.

## Run

Python 3.13.5 was used for testing. In the extracted directory:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m paysplit.reporting_demo
python -m paysplit.api_demo
```

The last command exposes a temporary customer demo on loopback `http://127.0.0.1:8000/docs`. It prints a temporary token. For the admin and reporting demonstration use `reporting_demo` (in-process HTTP TestClient). For a local admin-enabled application factory call `provision_admin(store, 'operator')` once via trusted local Python code, then `create_app(store, {customer_token: 'existing-user'}, admin_tokens={admin_token: 'operator'})`. Generate both tokens with `secrets.token_urlsafe(32)`; never commit tokens. No admin registration or money mutation HTTP endpoint exists. The default environment factory does not enable admin routes with credentials.

## Changes

- `reporting.py`: scoped history, summaries, ledger statements, CSV/PDF exports and successful-only receipts.
- `administration.py`: separate admin provisioning and read models.
- `reporting_api.py`: 16 new HTTP operations, including customer data export and admin inspection.
- `schema.sql`: timestamps for new activity/journals, append-only audit, persistent in-app notifications and report view.
- `api.py`: registers reporting routes, distinct optional administrator token mapping and no-store on v1 responses.
- `reporting_demo.py`: reproducible end-to-end local fixture.
- `tests/test_reporting.py`: 15 new tests; prior 96 retained.

## API

Customer: `/v1/me/summary`, `/v1/transactions`, `/v1/transactions/{kind}/{reference}`, `/v1/transactions/{kind}/{reference}/receipt.pdf`, `/v1/statements/{format}`, `/v1/notifications`, PUT `/v1/notifications/{notification_id}/read`, `/v1/me/export`.

Admin: `/v1/admin/overview`, `/v1/admin/users`, `/v1/admin/users/{user_id}`, `/v1/admin/users/{user_id}/transactions`, `/v1/admin/salary-receipts`, `/v1/admin/audit`, `/v1/admin/dead-letters`, `/v1/admin/runs/{run_id}`.

See `docs/openapi.local.json` for the provisional generated API contract. Older build guides and test results are preserved in `docs/`.

## Limits

All monetary amounts are kobo. History lists requested versus successfully allocated amounts; skipped/waiting items are instructions rather than posted movements. Statements use sealed journal entries and UTC **recording** dates, not settlement dates. Pre-v0.5 rows have no recoverable timestamps; all-history reports include them, dated statements reject them rather than invent dates. Opening/closing totals are per user liability account, not platform-wide accounting totals. PDFs are plain local test documents, not bank statements. Audit triggers identify owner context/system, not verified human actors; successful admin reads are audited, not all failed access attempts. Admin detail lists at most 100 per collection; individual history is paginated. Full statements are synchronous and require future limits/pagination for scale. No historical notifications are invented. Notifications are persisted, not emailed. No fees, reversals, wallet withdrawals, live provider reference semantics or full personal-data export beyond existing local records. SQLite and conservative single monthly execution policy remain. Figma and canonical OpenAPI unavailable. See build guide for requirements coverage and defense.
