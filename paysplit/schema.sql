PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, eligible INTEGER NOT NULL CHECK(eligible IN (0,1)));
CREATE TABLE IF NOT EXISTS destinations(id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), kind TEXT NOT NULL CHECK(kind IN ('wallet','beneficiary')));
CREATE TABLE IF NOT EXISTS rules(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, destination_id TEXT NOT NULL UNIQUE REFERENCES destinations(id), method TEXT NOT NULL CHECK(method IN ('fixed','percentage')), value INTEGER NOT NULL CHECK(typeof(value)='integer' AND value>0 AND value<=100000000000000 AND (method='fixed' OR value<=10000)), priority INTEGER NOT NULL CHECK(priority BETWEEN 1 AND 10), active INTEGER NOT NULL CHECK(active IN (0,1)));
CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY, user_id TEXT REFERENCES users(id), kind TEXT NOT NULL CHECK(kind IN ('asset','salary','reserved','wallet')), currency TEXT NOT NULL DEFAULT 'NGN' CHECK(currency='NGN'));
CREATE TABLE IF NOT EXISTS journals(id TEXT PRIMARY KEY, sealed INTEGER NOT NULL DEFAULT 0 CHECK(sealed IN (0,1)));
CREATE TABLE IF NOT EXISTS entries(id INTEGER PRIMARY KEY, journal_id TEXT NOT NULL REFERENCES journals(id), account_id TEXT NOT NULL REFERENCES accounts(id), side TEXT NOT NULL CHECK(side IN ('D','C')), amount INTEGER NOT NULL CHECK(typeof(amount)='integer' AND amount BETWEEN 1 AND 100000000000000));
CREATE TRIGGER IF NOT EXISTS journal_unsealed_insert BEFORE INSERT ON journals WHEN NEW.sealed<>0 BEGIN SELECT RAISE(ABORT,'must create unsealed'); END;
CREATE TRIGGER IF NOT EXISTS journal_seal BEFORE UPDATE ON journals WHEN OLD.sealed=0 BEGIN
 SELECT CASE WHEN NEW.id<>OLD.id OR NEW.sealed<>1 OR (SELECT COUNT(*) FROM entries WHERE journal_id=OLD.id)<2 OR (SELECT COALESCE(SUM(CASE side WHEN 'D' THEN amount ELSE -amount END),0) FROM entries WHERE journal_id=OLD.id)<>0 THEN RAISE(ABORT,'unbalanced journal') END;
END;
CREATE TRIGGER IF NOT EXISTS journal_immutable BEFORE UPDATE ON journals WHEN OLD.sealed=1 BEGIN SELECT RAISE(ABORT,'immutable journal'); END;
CREATE TRIGGER IF NOT EXISTS journal_no_delete BEFORE DELETE ON journals BEGIN SELECT RAISE(ABORT,'immutable journal'); END;
CREATE TRIGGER IF NOT EXISTS entry_insert BEFORE INSERT ON entries WHEN (SELECT sealed FROM journals WHERE id=NEW.journal_id)<>0 BEGIN SELECT RAISE(ABORT,'sealed journal'); END;
CREATE TRIGGER IF NOT EXISTS entry_no_update BEFORE UPDATE ON entries BEGIN SELECT RAISE(ABORT,'immutable entry'); END;
CREATE TRIGGER IF NOT EXISTS entry_no_delete BEFORE DELETE ON entries BEGIN SELECT RAISE(ABORT,'immutable entry'); END;
CREATE TABLE IF NOT EXISTS salary_receipts(id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), cycle TEXT NOT NULL, amount INTEGER NOT NULL CHECK(typeof(amount)='integer' AND amount BETWEEN 1 AND 100000000000000));
CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, receipt_id TEXT NOT NULL UNIQUE REFERENCES salary_receipts(id), user_id TEXT NOT NULL REFERENCES users(id), cycle TEXT NOT NULL, trigger TEXT NOT NULL CHECK(trigger IN ('automatic','manual')), status TEXT NOT NULL CHECK(status IN ('pending','successful','partially_completed','failed','no_rules')), UNIQUE(user_id,cycle));
CREATE TABLE IF NOT EXISTS allocations(id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), position INTEGER NOT NULL, rule_id TEXT NOT NULL, destination_id TEXT NOT NULL REFERENCES destinations(id), kind TEXT NOT NULL CHECK(kind IN ('wallet','beneficiary')), method TEXT NOT NULL, value INTEGER NOT NULL, priority INTEGER NOT NULL, requested INTEGER NOT NULL CHECK(requested>=0), available_before INTEGER, status TEXT NOT NULL CHECK(status IN ('waiting','skipped_zero','skipped_insufficient','pending','unknown','successful','failed')), UNIQUE(run_id,position));
CREATE TABLE IF NOT EXISTS payout_jobs(id TEXT PRIMARY KEY REFERENCES allocations(id), idempotency_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL CHECK(status IN ('pending','unknown','settled','failed')), provider_ref TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS outcome_events(id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES payout_jobs(id), outcome TEXT NOT NULL, provider_ref TEXT);
INSERT OR IGNORE INTO accounts(id,user_id,kind) VALUES ('clearing',NULL,'asset');

-- Durable payout outbox: insertion is atomic with reservation and payout creation.
CREATE TABLE IF NOT EXISTS dispatch_queue(
 job_id TEXT PRIMARY KEY REFERENCES payout_jobs(id),
 state TEXT NOT NULL CHECK(state IN ('ready','leased','retry_wait','review','done')),
 mode TEXT NOT NULL CHECK(mode IN ('dispatch','verify')),
 attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts>=0),
 due_at INTEGER NOT NULL DEFAULT 0,
 lease_token TEXT UNIQUE,
 lease_until INTEGER,
 reason TEXT,
 CHECK((state='leased' AND lease_token IS NOT NULL AND lease_until IS NOT NULL) OR
       (state<>'leased' AND lease_token IS NULL AND lease_until IS NULL))
);
CREATE INDEX IF NOT EXISTS dispatch_due ON dispatch_queue(state,due_at,job_id);
CREATE TABLE IF NOT EXISTS dispatch_attempts(
 job_id TEXT NOT NULL REFERENCES dispatch_queue(job_id),
 number INTEGER NOT NULL CHECK(number>0),
 mode TEXT NOT NULL CHECK(mode IN ('dispatch','verify')),
 token TEXT NOT NULL UNIQUE,
 started_at INTEGER NOT NULL,
 finished_at INTEGER,
 result TEXT,
 PRIMARY KEY(job_id,number)
);
CREATE TABLE IF NOT EXISTS dead_letters(
 job_id TEXT PRIMARY KEY REFERENCES dispatch_queue(job_id),
 reason TEXT NOT NULL,
 created_at INTEGER NOT NULL,
 resolved_at INTEGER
);
CREATE TRIGGER IF NOT EXISTS payout_enqueue AFTER INSERT ON payout_jobs BEGIN
 INSERT INTO dispatch_queue(job_id,state,mode) VALUES(NEW.id,'ready','dispatch');
END;
CREATE TRIGGER IF NOT EXISTS payout_queue_terminal AFTER UPDATE OF status ON payout_jobs
 WHEN NEW.status IN ('settled','failed') BEGIN
 UPDATE dispatch_attempts SET finished_at=MAX(started_at,CAST(strftime('%s','now') AS INTEGER)),result='superseded_by_outcome' WHERE job_id=NEW.id AND finished_at IS NULL;
 UPDATE dead_letters SET resolved_at=MAX(created_at,CAST(strftime('%s','now') AS INTEGER)) WHERE job_id=NEW.id AND resolved_at IS NULL;
 UPDATE dispatch_queue SET state='done',lease_token=NULL,lease_until=NULL,reason=NULL WHERE job_id=NEW.id;
END;
CREATE TRIGGER IF NOT EXISTS payout_queue_unknown AFTER UPDATE OF status ON payout_jobs
 WHEN NEW.status='unknown' BEGIN
 UPDATE dispatch_queue SET mode='verify' WHERE job_id=NEW.id AND state<>'leased';
END;
-- Conservative migration: legacy unresolved payouts may have been dispatched.
INSERT OR IGNORE INTO dispatch_queue(job_id,state,mode)
 SELECT id,CASE WHEN status IN ('settled','failed') THEN 'done' ELSE 'ready' END,'verify' FROM payout_jobs;

-- Local contract integration; immutable provider-account bindings.
CREATE TABLE IF NOT EXISTS collection_bindings(
 reference TEXT PRIMARY KEY, user_id TEXT NOT NULL UNIQUE REFERENCES users(id));
CREATE TABLE IF NOT EXISTS recipient_bindings(
 reference TEXT PRIMARY KEY, destination_id TEXT NOT NULL UNIQUE REFERENCES destinations(id));
CREATE TABLE IF NOT EXISTS provider_receipts(
 reference TEXT PRIMARY KEY, receipt_id TEXT NOT NULL UNIQUE REFERENCES salary_receipts(id),
 collection_reference TEXT NOT NULL REFERENCES collection_bindings(reference));
CREATE TABLE IF NOT EXISTS webhook_events(
 event_id TEXT PRIMARY KEY, event_type TEXT NOT NULL, fingerprint TEXT NOT NULL,
 received_at INTEGER NOT NULL, effect TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS collection_binding_no_update BEFORE UPDATE ON collection_bindings BEGIN SELECT RAISE(ABORT,'immutable binding'); END;
CREATE TRIGGER IF NOT EXISTS collection_binding_no_delete BEFORE DELETE ON collection_bindings BEGIN SELECT RAISE(ABORT,'immutable binding'); END;
CREATE TRIGGER IF NOT EXISTS recipient_binding_no_update BEFORE UPDATE ON recipient_bindings BEGIN SELECT RAISE(ABORT,'immutable binding'); END;
CREATE TRIGGER IF NOT EXISTS recipient_binding_no_delete BEFORE DELETE ON recipient_bindings BEGIN SELECT RAISE(ABORT,'immutable binding'); END;

-- v0.5: reporting metadata is not a mutable financial balance.
CREATE TABLE IF NOT EXISTS journal_clock(journal_id TEXT PRIMARY KEY REFERENCES journals(id), recorded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS activity_clock(kind TEXT NOT NULL CHECK(kind IN ('salary','allocation')), reference TEXT NOT NULL, recorded_at TEXT NOT NULL, PRIMARY KEY(kind,reference));
CREATE TABLE IF NOT EXISTS administrators(id TEXT PRIMARY KEY, active INTEGER NOT NULL CHECK(active IN (0,1)));
CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY, actor_kind TEXT NOT NULL, actor_id TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL, recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log BEGIN SELECT RAISE(ABORT,'immutable audit'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log BEGIN SELECT RAISE(ABORT,'immutable audit'); END;
CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), event TEXT NOT NULL, reference TEXT NOT NULL, recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), read_at TEXT, UNIQUE(user_id,event,reference));
CREATE INDEX IF NOT EXISTS notification_owner ON notifications(user_id,id);
CREATE INDEX IF NOT EXISTS audit_actor ON audit_log(actor_kind,actor_id,id);
CREATE TRIGGER IF NOT EXISTS report_journal_clock AFTER UPDATE OF sealed ON journals WHEN OLD.sealed=0 AND NEW.sealed=1 BEGIN
 INSERT INTO journal_clock VALUES(NEW.id,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
END;
CREATE TRIGGER IF NOT EXISTS report_salary AFTER INSERT ON salary_receipts BEGIN
 INSERT INTO activity_clock VALUES('salary',NEW.id,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
 INSERT INTO notifications(user_id,event,reference) VALUES(NEW.user_id,'salary_received',NEW.id);
END;
CREATE TRIGGER IF NOT EXISTS report_allocation AFTER INSERT ON allocations BEGIN
 INSERT INTO activity_clock VALUES('allocation',NEW.id,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
END;
CREATE TRIGGER IF NOT EXISTS audit_destination AFTER INSERT ON destinations BEGIN
 INSERT INTO audit_log(actor_kind,actor_id,action,target) VALUES('owner_context',NEW.user_id,'destination_created',NEW.id);
END;
CREATE TRIGGER IF NOT EXISTS audit_rule_insert AFTER INSERT ON rules BEGIN
 INSERT INTO audit_log(actor_kind,actor_id,action,target) SELECT 'owner_context',user_id,'rule_created',NEW.id FROM destinations WHERE id=NEW.destination_id;
END;
CREATE TRIGGER IF NOT EXISTS audit_rule_update AFTER UPDATE ON rules WHEN OLD.method<>NEW.method OR OLD.value<>NEW.value OR OLD.priority<>NEW.priority OR OLD.active<>NEW.active BEGIN
 INSERT INTO audit_log(actor_kind,actor_id,action,target) SELECT 'owner_context',user_id,'rule_changed',NEW.id FROM destinations WHERE id=NEW.destination_id;
END;
CREATE TRIGGER IF NOT EXISTS audit_run AFTER INSERT ON runs BEGIN
 INSERT INTO audit_log(actor_kind,actor_id,action,target) VALUES(CASE NEW.trigger WHEN 'automatic' THEN 'system' ELSE 'owner_context' END,CASE NEW.trigger WHEN 'automatic' THEN 'scheduler' ELSE NEW.user_id END,'split_started',NEW.id);
END;
CREATE TRIGGER IF NOT EXISTS report_run AFTER UPDATE OF status ON runs WHEN OLD.status<>NEW.status AND NEW.status<>'pending' BEGIN
 INSERT OR IGNORE INTO notifications(user_id,event,reference) VALUES(NEW.user_id,'split_'||NEW.status,NEW.id);
END;
CREATE TRIGGER IF NOT EXISTS report_payout AFTER UPDATE OF status ON payout_jobs WHEN OLD.status<>NEW.status BEGIN
 INSERT INTO audit_log(actor_kind,actor_id,action,target) VALUES('system','outcome_processor','payout_'||NEW.status,NEW.id);
 INSERT OR IGNORE INTO notifications(user_id,event,reference) SELECT r.user_id,'payout_'||NEW.status,NEW.id FROM allocations a JOIN runs r ON r.id=a.run_id WHERE a.id=NEW.id;
END;
CREATE TRIGGER IF NOT EXISTS report_skipped AFTER UPDATE OF status ON allocations WHEN OLD.status<>NEW.status AND NEW.status='skipped_insufficient' BEGIN
 INSERT OR IGNORE INTO notifications(user_id,event,reference) SELECT user_id,'insufficient_funds',NEW.id FROM runs WHERE id=NEW.run_id;
END;
CREATE TRIGGER IF NOT EXISTS audit_eligibility AFTER UPDATE OF eligible ON users WHEN OLD.eligible<>NEW.eligible BEGIN
 INSERT INTO audit_log(actor_kind,actor_id,action,target) VALUES('system','local_fixture','fixture_eligibility_changed',NEW.id);
 INSERT INTO notifications(user_id,event,reference) VALUES(NEW.id,'fixture_eligibility_changed',lower(hex(randomblob(16))));
END;
CREATE TRIGGER IF NOT EXISTS audit_webhook AFTER INSERT ON webhook_events BEGIN
 INSERT INTO audit_log(actor_kind,actor_id,action,target) VALUES('system','local_webhook','webhook_accepted',NEW.event_id);
END;
CREATE VIEW IF NOT EXISTS reporting_activity AS
 SELECT 'salary' AS type,s.id AS reference,s.user_id,s.cycle,s.amount AS requested_minor,s.amount AS actual_minor,'successful' AS status,NULL AS destination_id,NULL AS run_id,t.recorded_at
 FROM salary_receipts s LEFT JOIN activity_clock t ON t.kind='salary' AND t.reference=s.id
 UNION ALL
 SELECT CASE a.kind WHEN 'wallet' THEN 'wallet_allocation' ELSE 'beneficiary_transfer' END,a.id,r.user_id,r.cycle,a.requested,CASE a.status WHEN 'successful' THEN a.requested ELSE 0 END,a.status,a.destination_id,r.id,t.recorded_at
 FROM allocations a JOIN runs r ON r.id=a.run_id LEFT JOIN activity_clock t ON t.kind='allocation' AND t.reference=a.id;
CREATE TRIGGER IF NOT EXISTS journal_clock_no_update BEFORE UPDATE ON journal_clock BEGIN SELECT RAISE(ABORT,'immutable journal clock'); END;
CREATE TRIGGER IF NOT EXISTS journal_clock_no_delete BEFORE DELETE ON journal_clock BEGIN SELECT RAISE(ABORT,'immutable journal clock'); END;
CREATE TRIGGER IF NOT EXISTS activity_clock_no_update BEFORE UPDATE ON activity_clock BEGIN SELECT RAISE(ABORT,'immutable activity clock'); END;
CREATE TRIGGER IF NOT EXISTS activity_clock_no_delete BEFORE DELETE ON activity_clock BEGIN SELECT RAISE(ABORT,'immutable activity clock'); END;
