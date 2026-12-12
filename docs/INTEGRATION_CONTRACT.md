# Synthetic provider contract v0.4.0

This is an invented local testing protocol, not Paystack, Dojah or another vendor's API. Do not expose publicly or mix with real or legacy fixture-worker data. Only enabled through `create_app(store, tokens, webhook=LocalWebhook(...))`. Default app and env factory do not enable it. No real money, identity numbers, account numbers or biometrics are needed.

## Ingress

POST `/v1/local/webhooks` with raw UTF-8 JSON; headers `X-Local-Timestamp` (Unix seconds, ASCII digits) and `X-Local-Signature` (lowercase hex HMAC-SHA256). Sign `timestamp + '.' + raw_body`. Secret is a bytes value at least 32 bytes long; never commit it. Demo generates a random secret. Signed delivery timestamp must be within 300 seconds of server time; this is independent of the salary confirmation timestamp. Body limit 16,384 bytes; duplicate header names and duplicate JSON object keys are rejected. Real integrations must use exact vendor-specific signature, timestamp, acknowledgement and retry contracts, not this protocol.

Salary example:
```json
{"event_id":"evt1","event_type":"salary.confirmed","data":{"reference":"salary-a","collection_reference":"acct-a","amount_minor":60000000,"currency":"NGN","status":"confirmed","confirmed_at":"2026-12-09T23:30:00Z"}}
```

Payout example (key must be a real local payout key and recipient must match the stored binding):
```json
{"event_id":"evt2","event_type":"payout.updated","data":{"idempotency_key":"payout-example","recipient_reference":"recipient-a","reference":"transfer-a","amount_minor":10000000,"currency":"NGN","status":"settled"}}
```

Fields: event_id identifies notification; reference identifies financial movement; collection_reference resolves trusted local user binding; recipient_reference resolves destination; amount_minor is strict positive integer kobo; currency NGN; confirmed_at UTC timestamp; pay cycle calculated in Nigerian UTC+1. Payout idempotency_key identifies original logical instruction. Status must be confirmed for salary, pending/settled/failed for payouts. No client-selected user_id. Extra fields forbidden. Provider reference and amount conflicts cannot post a second journal. Bindings are trusted local setup only and immutable. An existing collection may still receive funds after eligibility revocation, but scheduler and execution block disbursement.

Response: HTTP 200 accepted/duplicate and effect label; 400 malformed JSON; 401 missing, invalid, stale or duplicate signature/timestamp; 409 conflicting binding, reference, terminal status or database constraint; 413 oversized body; 422 invalid schema or confirmation time; 503 database operational failure. Only committed events are acknowledged. Event fingerprint is normalized SHA-256 (not an authentication token). Accepted event metadata and financial changes commit atomically. Rejected events are not retained in this version; production needs durable quarantine, safe security telemetry and provider-specific handling. A dispatch attempt is a local prerequisite for payout events, not proof a remote request was sent. A trusted signed fixture result supplies the outcome; real provider adapter must verify authoritative status and all details before settlement. Terminal state cannot regress to pending; conflicting definitive outcome requires investigation. Reversals/chargebacks are not implemented here.

## Reconciliation

`reconcile(store, Statement(records, complete))` compares normalized records supplied independently of the ledger. This is a read-only full-history comparison of mapped collection receipts and attempted mapped payouts. It identifies duplicate external records, missing internal or external records, detail and status mismatches. Pending, undispatched, incomplete coverage and untracked legacy records prevent a clean matched result. `complete` is a caller assertion, not verified pagination or completeness. Internal invariant check uses a separate DB snapshot; production needs consistent cutoffs, provider fetch/pagination, durable reconciliation cases, scheduled polling, fees, reversals and independently obtained evidence. No balance correction is performed. Do not treat a local fixture match as actual bank reconciliation.
