# PaySplit — backend API prototype v0.2.0

Local development only. Builds directly on v0.1.0, preserving the SQLite ledger and tests. No real money, real personal information, external accounts, Figma, or remote repositories are used. Static development bearer tokens are **not** assessment authentication. Do not publish this API or forward the port publicly.

## Start

Python 3.11+ intended; tested with the interpreter recorded in `docs/TEST_EVIDENCE.txt`.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m paysplit.api_demo
```

Open `http://127.0.0.1:8000/docs` in the same environment. Use **Authorize** with the temporary token printed to the terminal (without the `Bearer ` prefix). If using Codespaces, use a private forwarded port only; never make it public. The demo starts with one eligible test user, one NGN 600,000 salary receipt and one fixed NGN 200,000 savings rule. Try `GET /v1/me/balances`, then `GET /v1/salary-receipts/demo-salary/preview`, then `POST /v1/runs` with `receipt_id` and the preview's `revision`. Repeat the same request: it returns the existing execution. Stop with Ctrl+C; temporary data is removed on normal exit.

The separate `python -m paysplit.demo` remains available for the original financial demonstration. For scripted local development only, `paysplit.api:create_app` accepts an initialized Store and a token-to-user mapping. `paysplit.api:app_from_env` requires `PAYSPLIT_LOCAL_ONLY=1`, `PAYSPLIT_DB`, and `PAYSPLIT_DEV_TOKENS` (JSON mapping of long randomly generated tokens to existing fixture users). Keep secrets outside version control. Bind to loopback. The local flag is an accidental-use guard, not a network security barrier.

## HTTP contract

| Method | Route | Purpose |
|---|---|---|
| GET | `/health` | Database connectivity |
| GET | `/v1/me/balances` | Own ledger-derived balances |
| GET/POST | `/v1/destinations` | List/create minimal wallet or beneficiary records |
| GET | `/v1/rules` | List own rules |
| PUT | `/v1/destinations/{destination_id}/rule` | Create/update the destination's single rule |
| GET | `/v1/salary-receipts` | List confirmed fixture receipts |
| GET | `/v1/salary-receipts/{receipt_id}/preview` | Read-only optimistic allocation preview |
| POST | `/v1/runs` | Confirm preview and start manual run |
| GET | `/v1/runs` | List own runs |
| GET | `/v1/runs/{run_id}` | Inspect own execution and current balances |

All `/v1` routes require a local bearer token. No HTTP endpoints can create fixture identities, approve KYC, credit salary, inject provider outcomes, settle payouts or inspect platform-wide accounts. The demo setup uses trusted local code instead. Responses exclude payout idempotency keys. List endpoints use bounded limit/offset pagination. A preview revision is a SHA-256 snapshot fingerprint, not a signed authorization token. The store checks it again under the same write transaction as execution. Existing runs for the same receipt are returned on repeat, even if the revision has since changed; this is intentional idempotent replay, not a new execution.

`docs/openapi.local.json` is generated from this implementation, not the missing Talent Nation canonical specification. FastAPI's default documented validation-error schema may differ from our custom runtime error envelope; the latter is described in the guide. Endpoint shapes are provisional.

## Architecture and requirements

HTTP request → token-to-user lookup → strict Pydantic schema → owner/eligibility checks → Store transaction → ledger/rule processing → typed response.

See `docs/BUILD_AND_EXPLAIN.md` for parameter contracts, defense and requirement mapping. `docs/TEST_EVIDENCE.txt` records executed tests and demo output. Original v0.1.0 documentation is preserved separately.

## Explicit gaps

- No real authentication, signup, email, KYC, provider webhooks, virtual accounts or payments. Beneficiary payouts stay pending until trusted local outcome code supplies a result. No external reconciliation, scheduler, retry worker or DLQ.
- SQLite retained; PostgreSQL driver/server and migration tests were unavailable in this environment. Do not treat SQLite concurrency results as PostgreSQL evidence.
- Minimal destination identifiers/types only; names, categories, bank/account lookup, wallet target, real user settings and full history are not implemented. Rule confirmation UI, admin, notifications, statements and Figma conformity are absent.
- One run per receipt/user-month remains conservative. Multi-deposit attribution and manual use of remaining eligible salary require policy clarification. Preview assumes funded payouts succeed and excludes provider fees; actual execution may skip, fail or wait.
- Local tokens are static, no real sessions, revocation, rate limiting, account recovery or production security review. No public deployment. All test data is synthetic.
- No canonical API contract yet. No requirement is claimed complete simply because these tests pass.
