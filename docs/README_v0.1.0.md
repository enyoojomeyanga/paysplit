# PaySplit financial core — v0.1.0

A **local, provider-independent assessment prototype**. This is not a deployed or production-ready fintech app. No external APIs are called; no real money or PII is used. The local `fixture_*` functions are test setup/outcome injectors and must never be exposed as public API endpoints. Actual authentication, KYC and payment sandboxes are mandatory for the assessment and remain unimplemented.

## Run

Python 3.11+ is the intended baseline; verified here on Python 3.13.5. The core uses only the Python standard library and SQLite. Pytest is a development dependency.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m paysplit.demo
```

The demo uses a temporary database and deletes it when finished. It never contacts a provider. No secret, external account, or environment variable is required.

## Files

| File | Responsibility |
|---|---|
| `paysplit/domain.py` | Exact NGN parsing, basis points, rule validation, ordering, preview, expected salary dates |
| `paysplit/schema.sql` | Local tables, unique constraints, immutable sealed journals and entries |
| `paysplit/store.py` | Atomic database operations, eligibility and ownership checks, deposit deduplication, split snapshots, payout reservations, local outcome handling, invariant verification |
| `paysplit/demo.py` | Reproducible illustrative salary scenario |
| `tests/test_core.py` | Unit, integration, concurrency and recovery tests |
| `docs/BUILD_AND_EXPLAIN.md` | Phase walkthrough, parameter contracts, limitations, defense questions |
| `docs/TEST_EVIDENCE.txt` | Actual execution output |

## Architecture

`confirmed salary fixture → atomic ledger credit → explicit automatic/manual start_run → snapshot rules → priority execution → wallet journal or beneficiary reservation → durable payout job → trusted outcome fixture → settle/release → continue → internal verification`

The start-run method is a shared execution entry point. There is no automatic trigger service yet. A pending or unknown payout blocks lower-priority instructions in that run; a definitive failure releases funds and processing continues. A persistent unique idempotency key exists for each payout job, but **external** idempotency requires provider support and integration tests. The job table is not yet a full outbox relay, retry scheduler or DLQ.

## Assessment mapping

- PRD FR-06: local eligibility and ownership checks (not real authentication or KYC).
- FR-08: expected monthly date calculation, including short months (no date-triggered movement).
- FR-14–19: fixed and percentage calculations, ordered rule snapshots, uniqueness, eligibility, skip-and-continue, receipt and cycle deduplication (partial implementation).
- FR-27: local sealed double-entry journals, derived balances and compensating release.
- FR-28: local duplicate prevention, durable pending reservations and trusted outcome replay protection (partial implementation).
- FR-20–23: programmatic run report and balances only; no UI, receipts or statements.
- Project Scope §5: internal financial correctness and concurrency tests; external reconciliation is not implemented.

## Important limits

SQLite is a portable development choice, **not the approved deployment database**. PostgreSQL migration, database privileges, row-level locking and concurrency retesting remain necessary. The SQLite database file is trusted: a privileged file owner can bypass triggers or change schema. Local eligibility is fixture data, not identity proof. Report and rule methods take a trusted caller's user ID; real API must derive that ID from verified authentication, not a client-provided field.

One confirmed salary receipt per execution and one execution per user/month are enforced. Additional confirmed receipts in a claimed month are credited but cannot start a second run; handling multiple qualifying deposits in one cycle, manual allocation of residual eligible funds, and a formal pay-cycle attribution policy are outstanding product decisions. This conservative rule avoids duplicating allocations. There is no automatic execution on ingestion, no scheduler, no provider fees, no transaction limits other than a provisional local amount ceiling, no account provisioning, no refunds of settled transfers, no real reconciliation, no webhook verification or external dispatch. No complete functional requirement is claimed solely from these unit tests.

Do not connect this prototype to live financial services.
