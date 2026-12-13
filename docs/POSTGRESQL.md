# PostgreSQL foundation — v0.6.0 candidate

The existing SQLite build remains the stable local demo. This feature branch adds a PostgreSQL 17 schema and a separate opt-in Store. This is a sandbox-only candidate; it does not implement production authentication, payment adapters, or an import of SQLite history.

## Setup
Use an empty dedicated PostgreSQL database or a new schema. Do not run on live customer data. Install `requirements-dev.txt` and `requirements-postgres.txt`. Set DATABASE_URL privately in the environment, with TLS required for hosted services. Never put the URL in Git or terminal output. Run:
```sh
python -m paysplit.postgres migrate
python -m paysplit.postgres check
```
For automated tests only, use a disposable database with schema creation/deletion privileges and set PAY_SPLIT_TEST_DATABASE_URL privately; then run `python -m pytest -q`. Tests use isolated randomly named schemas and remove only those schemas. The GitHub workflow uses a disposable PostgreSQL service, not customer data. When that variable is missing the database-backed cases are skipped.

## Engineering decisions
- BIGINT stores minor units exactly; PostgreSQL aggregate NUMERIC values are checked for integral values before converting to Python integers.
- Native PL/pgSQL triggers enforce sealed immutable journals, balanced entries, atomic queue creation and audit/notification behavior. A deferred constraint blocks committing an unsealed journal.
- A transaction-scoped advisory lock serializes application financial writes at READ COMMITTED. The lock is intentionally coarse for safety and is a throughput trade-off; it does not protect writers that bypass the application. External API calls remain outside the lock. Explicit read transactions use repeatable-read snapshots.
- Parameter binding stays in Psycopg. The narrowly scoped adapter translates existing internal SQL placeholders and the known SQLite compatibility operations; user text is not SQL. Existing sanitized error handling is retained.
- Separate schema migration is explicit and versioned. No SQLite data migration is attempted. No production permissions or RLS policy is claimed.
- SQLite-specific legacy tests are retained. PostgreSQL integration tests exercise the actual database; passing SQLite tests alone is insufficient.
- The adapter can be injected into create_app for local tests. The standard API demo still uses SQLite and must not be publicly exposed. Deployment/authentication/role privileges, provider-specific constraints, data migration, and operational validation remain outstanding.

## Defense
Explain why BIGINT and integral conversion preserve exact amounts; why the advisory lock must be acquired before reading balances; why it is cooperative; why a database commit cannot roll back an external transfer; how a deferred journal check differs from a row CHECK; why independent provider reconciliation is still required.
