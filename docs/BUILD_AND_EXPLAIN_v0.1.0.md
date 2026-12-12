# Build and explain — v0.1.0

## Phase 1 — Money and dates

`domain.py`: `parse_ngn` accepts a decimal string, splits whole naira and kobo, right-pads the fraction, and returns an integer. `minor` rejects booleans, floats, negatives, and values outside the local ceiling. Percentage is represented in basis points, where 10000 = 100%. Floor division keeps residual fractional kobo in the salary account. `expected_date` clamps the requested day to the final day of the month. No scheduling side effect occurs.

Why: integer arithmetic avoids binary floating-point errors; decimal strings prevent accepting already-rounded floating-point values. A displayed expected date is not evidence of a deposit.

Defense: Explain `salary_minor * bps // 10000`. Calculate 33.33% of 101 kobo. Why does rounding down preserve funds? Why is `True` rejected despite Python's bool/int relationship?

## Phase 2 — Rules

`Rule` is a frozen dataclass: fixed rules carry kobo, percentage rules carry basis points. Priorities range 1–10; creation order is a database sequence and final tie-break is ID. `ordered_rules` rejects duplicate destinations and IDs, filters active rules, then sorts. `preview` is an optimistic estimate; it never writes a journal.

Why: pure functions are easy to test and isolate. Historical execution copies the requested amount, destination, method, value, and priority into the allocation table. Editing a rule cannot retroactively change that snapshot.

Defense: Why does 10% use original salary, not remaining balance? What happens if a large rule is skipped? Why must preview be recalculated at execution time?

## Phase 3 — Database and ledger

`schema.sql`: users, destinations, rules, accounts, journals, entries, salary receipts, runs, allocations, payout jobs and outcome events. Foreign keys protect relationships. Unique constraints prevent multiple rules per destination and repeated receipt/cycle execution. SQLite `BEGIN IMMEDIATE` serializes writes. `Store.tx` commits on success, rolls back on error. `_post` creates an unsealed journal, writes two entries, seals it and checks affected balances. Triggers refuse unbalanced sealing or modifications to posted data. Balances come from sealed entries only.

Accounting illustration (custodial-style sandbox model, not a legal custody determination):

| Event | Debit | Credit |
|---|---|---|
| Confirmed salary | Provider clearing asset | Salary liability |
| Wallet allocation | Salary liability | Wallet liability |
| Payout reservation | Salary liability | Reserved liability |
| Confirmed settlement | Reserved liability | Provider clearing asset |
| Definitive failure | Reserved liability | Salary liability |

Why: a reservation is not a completed transfer. On confirmed failure we append a release rather than erase the reservation. Account ownership checks are separate from accounting consistency. SQLite is chosen for portability; future PostgreSQL implementation must reproduce these invariants with appropriate privileges and transactional enforcement.

Defense: Explain assets versus liabilities, journal versus entry, foreign keys, unique constraints, transaction rollback, and why a balanced ledger can still disagree with a provider.

## Phase 4 — Execution

`start_run`: checks eligibility and receipt ownership inside a transaction. Returns the existing run for repeated trigger on the same receipt. Rejects another receipt trying to claim the same cycle. Snapshots active rules. `_advance` uses source receipt amount minus previously successful instructions, bounded by the actual salary account balance. Wallet postings are immediate within this local ledger. External instructions reserve funds and produce a durable payout record; lower priorities wait until the outcome is known. On definitive failure release funds and continue. Eligibility revocation blocks further unstarted allocations; resolving a previously submitted job remains possible.

Why: this implements priority semantics without guessing whether a pending bank transfer will succeed. Sequential execution sacrifices throughput for a simple, defensible ordering policy. Manual and automatic requests share the same deduplication boundary. No scheduler exists yet.

Defense: Two requests race for the same salary. Which constraint stops double execution? Why are unknown and failed separate? Why should verified settlement be recorded even after eligibility revocation?

## Phase 5 — Durable payout state and recovery

`fixture_outcome` is explicitly local-only. An outcome event has a unique ID; identical replays do not post again. Conflicting events fail. Settled requires a provider reference; references are unique across jobs. Confirmed final states cannot silently regress. Unknown preserves reserved funds. Failure releases. The job UUID-derived key remains unchanged across outcomes. No external dispatch, retry worker, webhook, or DLQ is provided yet.

Why: retry safety requires both local uniqueness and external provider semantics. The local fixture simulates events for tests, not an assessment-compliant integration.

Defense: What if a provider succeeds but the response is lost? Why should we verify before retrying? What would a transactional outbox publisher need that this job table lacks?

## Phase 6 — Internal verification

`verify` reports unsealed/unbalanced journals, negative account balances, clearing versus liabilities mismatch, excessive per-receipt allocations and reservation mismatches. Empty result means these checks passed, not that an external bank agrees. `report` is a consistent read transaction and restricts access to a run's owner (assuming trusted identity supplied by caller).

Why: internal invariants catch corruption and logical errors. Independent provider records are necessary for reconciliation, not yet available.

Defense: Give an example of an internally balanced but externally wrong transaction. How would you reconcile provider records without posting duplicate money?

## Parameter registry

| Name | Type and origin | Purpose and checks |
|---|---|---|
| `user_id` | string, trusted local caller | ownership; production must derive from authenticated subject |
| `eligible` | bool, test fixture | local financial gate; real identity verification required |
| `receipt_id` | safe identifier, trusted fixture | unique confirmed deposit; mismatched replays rejected |
| `cycle` | YYYY-MM, trusted fixture | one execution per user/month; attribution policy provisional |
| `amount` / `salary_minor` | integer kobo | positive, local max 10^14 kobo; no provider limit claim |
| `destination_id` | identifier | own destination; wallet or beneficiary |
| `rule_id` | identifier | unique, stable across reconfiguration |
| `method` | fixed / percentage | selects units of `value` |
| `value` | positive integer | fixed kobo or 1–10000 basis points |
| `priority` | int 1–10 | ascending, creation order breaks ties |
| `active` | bool | drafts do not execute; activation requires eligibility |
| `creation_order` | positive int, DB sequence | stable tie-break |
| `trigger` | automatic / manual | records winning execution origin |
| `run_id` | generated UUID | durable execution identity |
| `job_id` | generated allocation UUID | stable logical payout identity |
| `idempotency_key` | generated string | persistent local payout key, not external guarantee |
| `event_id` | safe identifier, trusted fixture | deduplicate local outcome event |
| `outcome` | unknown / settled / failed | legal outcome classification; real provider evidence needed |
| `provider_ref` | optional safe identifier | required on settlement and unique across local jobs |
| `day` | int 1–31 | expected date only, clamps to month end |

## Personal mastery log (complete before moving on)

For each phase write: problem; first-principles explanation; parameter origins and destinations; choice and alternative; success trace; failure trace; tests executed and observed output; independent reconstruction; defense answers; unresolved gaps. Do not copy the solution when reconstructing. Required exercise: independently implement `parse_ngn`, `Rule.requested`, and priority-based preview, then test them. Next explain the reservation/settlement/release journals without notes.

## Decision register

- Python standard library: minimal dependencies for immediate offline work.
- SQLite: testable local substitute, not final PostgreSQL approval.
- Sequential payout processing: chosen for deterministic priority and failure handling; measure throughput later.
- One receipt/run/month: conservative temporary interpretation; product clarification required for multiple salary credits and manual residual allocation.
- Floor rounding, zero-kobo skip, NGN only, local maximum 10^14 kobo: provisional implementation choices; actual limits and fees must come from provider and policy.
- No HTTP endpoints exposing fixture functions. No external account setup, Figma design, cloud deployment, provider integrations or remote repository mutations.
