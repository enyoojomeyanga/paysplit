# v0.4.0 Build and Explain — provider foundations

Previous lessons are retained in versioned documents. Read INTEGRATION_CONTRACT.md for exact field rules and error contract.

## A — Provider ports
Build: `providers.py` defines dispatch, verify, collection provisioning, test pay-in and KYC start/status interfaces. Both identity and liveness must be approved for an approved normalized KYC result. This is pure logic, not an implementation of a real identity service and never changes user eligibility. Why: isolate provider-specific assumptions from the ledger. Defense: distinguish interface, adapter, test double, and trusted result. Reconstruct the two-check status reducer.

## B — Inbound verification
Build: `webhooks.py` defines the local envelope, HMAC, timestamp, body-size cap, strict schema and replay controls. `api.py` exposes an opt-in local-only route. Why: authenticate raw bytes before parsing; constant-time comparison reduces timing leakage; timestamp limits replay age; database event/reference uniqueness prevents repeat effects even within valid window. Defense: why does hashing alone not establish authenticity? What changes if JSON whitespace changes? Why use signed delivery timestamp rather than event occurrence date?

## C — Transaction boundaries
Build: immutable collection and recipient bindings, provider receipt references and accepted webhook inbox. Posting and event insertion share one transaction. The scheduler subsequently finds confirmed salary. Payouts require matching amount, recipient, key, currency and a prior dispatch claim; pending means unknown, not success. Why: do not trust the payload to choose a user or amount. Defense: demonstrate two event IDs for one salary; prove rollback on event insertion failure; explain why revoked KYC blocks spending but does not erase a received credit.

## D — Reconciliation
Build: `reconciliation.py` takes an independent normalized statement input and compares reference, account, amount, status and coverage. No writes. Why: a balanced ledger can still disagree with a provider. Defense: create a balanced but externally wrong ledger scenario; explain why incomplete statements must not be called reconciled; why never auto-correct uncertain transfers?

## E — Validation evidence
Run `python -m pytest -q` and `python -m paysplit.integration_demo`. The demo uses FastAPI TestClient (in-process HTTP/ASGI), a random local secret and explicitly synthetic provider events; it does not contact a remote provider. Review TEST_EVIDENCE.txt. For each module create your own log with parameters, allowed values, trust boundary, alternatives, failure mode, test command and actual output. Reconstruct one test and one critical function from memory. Target 85% plus no critical security or accounting misconceptions; mastery is not automatically certified by test results.

## Decision records
ADR-007: provider contracts separated from implementations; avoids unverified vendor assumptions. ADR-008: local HMAC protocol uses 300-second window and 16 KiB cap, provisional defaults; raw bodies not stored to minimize sensitive data exposure. ADR-009: immutable provider bindings avoid silent destination changes; replacement workflow deferred. ADR-010: read-only reconciliation, no auto-correction. Alternatives include broker-based inbox, provider SDK direct coupling, storing raw payloads and automatic reconciliation adjustments; rejected for this local slice due to added infrastructure, vendor coupling, privacy or financial risk. Production requires actual provider verification, durable rejected-event handling, and operational monitoring.
