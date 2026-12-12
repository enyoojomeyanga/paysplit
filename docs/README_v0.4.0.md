# PaySplit v0.4.0 — Provider integration foundations

Cumulative local-only assessment prototype: financial core, REST API, durable job automation, synthetic signed webhook contract and read-only statement reconciliation. No real provider or authentication integration is activated. Do not expose publicly or use real personal or financial data. Do not mix the standalone synthetic worker demo and webhook demo in the same database.

## Setup

Python 3.13 was used for testing. From the extracted project root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m paysplit.integration_demo
```

The integration demo uses a disposable database, random HMAC secret and in-process HTTP requests. It posts a signed salary event, repeats it, runs the scheduler, claims a payout and supplies a synthetic signed settlement. It then compares two synthetic statement records with the ledger. No network provider call occurs.

Previous local demonstrations remain available: `python -m paysplit.api_demo` (private local port only), `python -m paysplit.demo`, and worker commands in docs/README_v0.3.0.md. The webhook route is disabled by default; see docs/INTEGRATION_CONTRACT.md for explicit local setup. The default OpenAPI and opt-in local webhook OpenAPI are generated separately. Neither is Talent Nation's official contract.

## What changed

- `paysplit/providers.py`: typed ports for payout, collection and identity services; KYC result reducer.
- `paysplit/webhooks.py`: local HMAC ingress, strict schemas, stable event fingerprint, reference deduplication and atomic financial posting.
- `paysplit/schema.sql`: four additional tables and immutable provider-account bindings.
- `paysplit/api.py`: optional local webhook endpoint with bounded streamed body and consistent errors.
- `paysplit/reconciliation.py`: read-only statement comparator and coverage caveats.
- `paysplit/integration_demo.py`: reproducible synthetic scenario.
- `tests/test_integration.py`: new integration tests alongside all previous tests.

## Documentation

See `docs/BUILD_AND_EXPLAIN.md`, `docs/INTEGRATION_CONTRACT.md`, `docs/TEST_EVIDENCE.txt`, `docs/openapi.local.json` and `docs/openapi.webhook.local.json`. Earlier release docs are preserved under versioned names.

## Outstanding assessment requirements

Real sandbox authentication, Nigerian BVN or NIN + liveness, actual virtual account provisioning and test pay-ins/transfers, real provider status verification and reconciliation, PostgreSQL migration, secure deployment and actual scheduler hosting, admin and reporting, frontend and official Figma/OpenAPI conformity. The one-execution-per-month restriction remains. Fees, reversals, provider account changes, rejected-event quarantine, rate limiting, key rotation and consistent reconciliation cutoffs remain outstanding. The synthetic integration is not evidence of a real provider's API behaviour or production readiness.
