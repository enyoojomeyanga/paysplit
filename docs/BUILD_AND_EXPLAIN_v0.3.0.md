# v0.3.0 — build and explain: durable automation

## Requirements and design
FR-18/19/28: confirmed salary triggers automatic execution, manual and automatic compete for the same unique cycle, priority is preserved, unknown transfer outcomes are verified before retries. Project Scope §5: money correctness, scheduling, idempotency, retries. No expected-date trigger. Local synthetic provider only; real provider verification, webhook signature checking, external reconciliation and live hosting are not implemented.

## Phase 10A: atomic outbox
`schema.sql` adds `dispatch_queue`, `dispatch_attempts`, `dead_letters`. A trigger inserts the queue row when the existing core inserts a payout job. The reservation journal, allocation status, payout job and outbox share the same transaction. If the queue insert fails, all are rolled back. There is no broker to lose a message between commit and publish. This is a database-backed outbox/queue, not a separate publish service. Existing unresolved jobs are backfilled as verification-only because their dispatch history is unknown.

## Phase 10B: scheduler
`Automation.schedule(limit=100)` scans confirmed receipts for eligible users with active rules and no run for the cycle; calls existing atomic `start_run`. The same uniqueness constraints protect manual and automatic paths. It also resumes waiting instructions for users whose eligibility has been restored. The scheduler is invoked by a local CLI loop; it is not an installed hosted cron service. The receipt itself is persisted before execution and can be discovered after a missed tick. Multiple receipts in a month remain unsupported for additional execution; older unexecuted receipts can be picked up after eligibility/rules become active. Confirm policy before real integration. The scan uses cycle then insertion order, not an independently authenticated payroll timestamp.

## Phase 10C: claim and lease
`claim()` uses SQLite BEGIN IMMEDIATE, then claims one due row with a unique random lease token and deadline. A persistent attempt record is inserted atomically. Only the current token may commit an outcome and only before the deadline. Expired jobs enter verification-only recovery, even if the worker crashed before contacting the provider. This conservative policy may require manual review for a never-sent payment. A lease fences database writes; it does not stop a network call by an old worker. Future real providers must guarantee idempotency and support reliable verification. Dispatch eligibility is rechecked immediately before dispatch; revocation racing a network request is not fully preventable by local checks.

## Phase 10D: dispatch, retry and review
`Job` contains ID, stable key, destination, exact kobo amount, mode, attempt number and token. No real bank details. `Outcome` is a trusted internal contract: settled (must carry reference), failed (definitive), unknown (including pending/timeout/malformed), not_sent (positive proof of no dispatch). A timeout is never not_sent. An unknown outcome or expired lease enters verification-only mode; a proven not_sent can retry using the same key. Delays: min(60, 2**attempts) seconds. Default budget: six total claims including dispatch and verification. At exhaustion, record a dead letter, keep reservation, stop automatic work. Revocation before dispatch also isolates the job. A trusted fixture operator can supply a definitive result with `review_resolution`; no public/admin endpoint, no replay and no refund on uncertainty. The result and financial state update share a DB transaction. Test adapter persists synthetic effect by key in its own transaction; it is not independent external evidence. Real adapter must validate amount/currency/recipient/reference and authenticate responses; no real credentials yet. No jitter, rate limit, lease heartbeat or network timeout enforcement in this local version.

## Parameter registry
| Parameter | Type / source | Validation and purpose |
|---|---|---|
| job_id | UUID string from allocation | FK / primary key; one instruction |
| idempotency_key | persistent string from payout | unique; reused across attempts |
| destination | internal ID | owned by user in core; no actual bank coordinates |
| amount_minor | integer from rule snapshot | existing exact-money constraints |
| mode | dispatch/verify | check constraint; unknown cannot dispatch |
| attempts | nonnegative integer | atomic increment, bounded by configured budget |
| lease_token | random UUID hex | unique; checked at completion |
| lease_until | integer UTC epoch seconds | current clock + lease_seconds; expires at equality |
| due_at | integer UTC epoch seconds | claim only when due |
| lease_seconds | integer, default 30 | 1–3600; local design default, not provider SLA |
| max_attempts | integer, default 6 | 1–20; includes verification attempts |
| limit | integer, default 100 | 1–1000; limits each scheduler query |
| outcome/reference | trusted local adapter | status allowlist; settlement reference validated; never accept arbitrary browser outcome |

## Defense questions
1. Why is queue insertion in the same transaction as reservation? What happens if it fails?
2. Why does a unique payment key differ from a lease token?
3. Trace a crash after the external effect but before local commit. Why not refund or resend?
4. Why can a confirmed receipt trigger a late automatic run, but an expected salary date cannot?
5. What distinguishes a transport failure from a definitive rejection?
6. What does DLQ mean for the ledger? Does exhausting retries prove failure?
7. Why do passing local concurrency tests not demonstrate PostgreSQL or real provider correctness?
8. Rebuild the backoff formula and then write a test for a stale lease completion.

## Personal log (fill independently)
Module; problem; inputs and origins; constraints; alternatives and trade-offs; trace success/failure; test command/actual result; independent reconstruction; unanswered defense questions. Do not mark mastered until independently explained. Previous guides preserved as versioned files.
