# Rule review and private beneficiary verification

The new wallet-mode rule review and confirmation endpoints are owner-scoped:
- POST /v1/wallet-ledger/destinations/{destination_id}/rule/review
- PUT /v1/wallet-ledger/destinations/{destination_id}/rule/reviewed

A review validates the current destination, rule, eligibility and recipient approval; it does not mutate state. Confirmation checks the SHA-256 revision inside a write transaction before saving. A material change disables automatic consent, requiring a new opt-in. Inactive configuration remains available before KYC. Active beneficiary rules require approved exact bank details. The frontend now uses these routes, supports editing and active/inactive filters. Prior execution snapshots remain untouched. The older rule endpoint is retained for compatibility and does not require this review step; it remains an outstanding API consolidation task. Rule names (up to 80 characters) are stored separately from financial settings and included in the reviewed revision. Older requests without a name preserve the current name; a name-only edit does not revoke automatic consent. Existing unnamed rules are shown as Unnamed until edited. The additive hp_rule_names table is created by sandbox migration; no existing financial rows need to be rewritten. Distinct draft/paused/deleted state is not completed.

Private recipient lookup is a trusted operator operation, not an unrestricted public endpoint. Only after confirming the specific HePaid sandbox name enquiry is free, with the private environment configured and database migrated:

    python -m paysplit.recipient_cli --env-file .env --confirmed-free-sandbox-lookup

Enter the customer and beneficiary destination references, verified bank code and authorized sandbox account number locally. The account number prompt hides input. Type VERIFY to authorize one lookup. Already persisted matching evidence is reused without another call; a different account requires a new destination. A timeout may still incur provider usage, so do not blindly retry. Simultaneous operator invocations are not deduplicated across the external request. Customer confirmation remains mandatory; lookup cannot initiate a transfer. Archived destinations are rejected by the operator precheck, and database triggers prohibit archived recipient inserts or updates. No real provider requests were made in this change. The flag records the operator's confirmation, not an independently guaranteed provider fee policy.

Keep .env ignored by Git. Never share keys, DB connection strings, tokens, verification codes, BVN/NIN or account details in chat, screenshots, source or CI logs. Redact these values from diagnostic output. Actual sandbox verification is outstanding.
