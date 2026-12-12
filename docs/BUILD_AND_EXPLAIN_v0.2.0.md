# Build and Explain — v0.2.0

## Phase 09A: Transport layer

`paysplit/api.py` exposes FastAPI routes. HTTP is the transport; the store remains the financial authority. GET requests retrieve state; POST creates a destination or confirms a run; PUT sets one destination's rule. The API does not post journals directly. This separation permits changing the frontend independently of the ledger. FastAPI's dependency system resolves the local principal before protected business operations; this is a local test credential, not user registration or KYC.

## Phase 09B: Validation and authorization

Pydantic validates type, range and required fields, rejecting extra fields. This prevents JSON `true`, a string or fractional value from being accepted as integer money. A user ID is never accepted as a body parameter. The token maps to a fixture user on the server. Store queries filter by ownership. A wrong-owner record returns 404, avoiding resource existence disclosure. Active rules and execution require the existing eligibility check. Database errors are sanitized rather than exposing SQL or raw inputs.

| Parameter | Origin | Type/range | Destination | Rationale |
|---|---|---|---|---|
| Authorization | HTTP header | Bearer; configured random token >=32 ASCII chars | principal dependency | Local identity boundary only |
| destination_id | Server UUID or existing fixture ID in route | 1–100 ASCII letters/digits/underscore/hyphen | owned destination lookup | Stable identity |
| kind | JSON body | wallet / beneficiary | destinations | Distinct accounting paths |
| method | JSON body | fixed / percentage | rules | Different allocation formula |
| value | JSON body | strict int, 1–10^14 kobo for fixed; 1–10000 bps for percentage | domain.Rule | Exact money; local ceiling not provider limit |
| priority | JSON body | strict int 1–10 | domain.Rule | Deterministic ordering |
| active | JSON body | strict bool, default false | eligibility check / rule | Safe draft default |
| receipt_id | route or confirmation body | same identifier pattern | owned confirmed receipt | Identifies source funds |
| revision | preview response echoed in POST | 64 lowercase hexadecimal characters | same-transaction snapshot comparison | Detects changed inputs before starting run |
| limit / offset | query string | 1–100 / 0–100000 | list queries | Bounded result size |

HTTP error envelope: `{"error":{"code":"PREVIEW_STALE"}}`. Validation errors additionally return field paths/types (no raw submitted values). 401 missing/invalid token; 403 eligibility blocked; 404 missing/other-user resource; 409 stale preview, claimed cycle, conflicting constraints, no active rules; 422 malformed input; 503 SQLite operational error. A 500 can still occur for unexpected faults. Not provider-specific error codes.

## Phase 09C: Preview and confirm

`Store.preview_run` reads a consistent SQLite snapshot and invokes the existing allocation preview. It hashes a canonical JSON representation of user, receipt, cycle, original salary, available amount and ordered active rules. The revision is returned to the client. `Store.start_run` accepts the expected revision and recalculates it under `BEGIN IMMEDIATE`, before creating the run. A rule change or relevant balance change causes a 409 and no run is created. This reduces the time-of-check/time-of-use race. The digest isn't secret, isn't a signature, and cannot prove human consent; real authenticated review UI and request-security controls are still needed. Existing run lookup precedes revision checking to allow harmless idempotent replay. Forecasts exclude fees and assume successful funded payouts; lower priorities wait for definitive payout outcomes in execution.

## Phase 09D: Contract and tests

FastAPI generates the local OpenAPI document. Swagger UI is an interactive API client, not the final user interface. `tests/test_api.py` tests HTTP contracts with TestClient, strict invalid inputs, identity isolation, KYC gating, preview staleness, repeated and concurrent confirmation, pending external transfers, and bounded list queries. These run in process against real temporary SQLite files, not provider APIs.

## Requirement traceability (partial coverage)

FR-06: local eligibility checks; real authentication/KYC still missing. FR-09/12: minimal destination creation only. FR-14–17: rule creation/update/draft/activation, one per destination; full details and delete absent. FR-18–19: manual preview/confirmation plus existing engine; automatic scheduler and real provider execution absent. FR-20–22: basic run and balance/receipt reads only. FR-26–28: local identity isolation, ledger and repeat prevention; production security/reconciliation unverified. All other features deferred or unchanged.

## ADR-007: Why FastAPI now?

Alternative: raw Python HTTP server, Flask, Django REST Framework. FastAPI supplies typed validation, dependency injection and OpenAPI while preserving the existing Python core. Costs: third-party dependencies and framework-specific conventions; the ASGI deployment model must be learned. SQLite remains the development store because no PostgreSQL service/driver was available. PostgreSQL migration is a separate acceptance gate, not an untested dialect substitution.

## Personal mastery worksheet

For every endpoint, trace the origin of each argument through request validation, identity, store query, transaction, response. Record what data is trusted, what is untrusted, what can fail and how it fails safely. Run a successful request and a deliberately invalid request; record real status and body. Reconstruct a read-only route and the integer input model without copying. Explain why a token identifies a caller, but KYC controls whether they may disburse. Explain why a preview hash is neither an authentication token nor proof of human consent. Explain why checking the hash outside the transaction would be unsafe. Explain why a duplicate request returns an existing run. Explain why a 200 can legitimately describe a pending payout. Explain why local fixture methods must never be exposed publicly. Compare 401/403/404/409/422 and distinguish a database transaction from an HTTP request. Finally, explain why the local OpenAPI contract is provisional and why SQLite test results cannot certify PostgreSQL.

Gate: independently explain, reconstruct and test the critical pieces, with no critical financial or authorization misconceptions. Record your own answers in a separate log rather than presenting this guide as your own understanding.
