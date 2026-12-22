PRAGMA application_id=1095717642;
PRAGMA user_version=13;
CREATE TABLE project(
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), project_id TEXT UNIQUE NOT NULL,
 database_uuid TEXT UNIQUE NOT NULL, next_number INTEGER DEFAULT 1,
 seq INTEGER DEFAULT 0, epoch INTEGER DEFAULT 0);
CREATE TABLE plugin_versions(plugin TEXT PRIMARY KEY, version INTEGER NOT NULL);
INSERT INTO plugin_versions VALUES('fixture',1);
CREATE TABLE files(
 id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, subject TEXT, rev INTEGER,
 kind TEXT, digest TEXT, size INTEGER, retired REAL, created REAL DEFAULT (unixepoch('subsec')));
CREATE INDEX owned ON files(subject,rev);
CREATE TABLE leases(
 kind TEXT, key TEXT, holder TEXT, boot TEXT, until REAL, generation INTEGER,
 PRIMARY KEY(kind,key));
CREATE TABLE outbox(
 id TEXT PRIMARY KEY, subject TEXT, rev INTEGER, destination TEXT,
 kind TEXT CHECK(kind IN ('pr.comment','issue.comment','chat.post')) NOT NULL,
 purpose TEXT, intent TEXT, seat TEXT, created REAL, expires REAL, status TEXT, due REAL,
 retries INTEGER DEFAULT 0, stop TEXT, quarantine INTEGER DEFAULT 0,
 event TEXT, event_type TEXT, seq INTEGER, finished REAL,
 UNIQUE(subject,rev,destination,purpose));
CREATE INDEX pending ON outbox(due) WHERE stop IS NULL AND quarantine=0
 AND status NOT IN ('confirmed','rejected');
CREATE TABLE sync_files(
 operation TEXT REFERENCES outbox, file TEXT REFERENCES files, PRIMARY KEY(operation,file));
CREATE INDEX pinned ON sync_files(file);
CREATE TABLE attempts(
 operation TEXT, number INTEGER, generation INTEGER, status TEXT,
 intent TEXT, sender TEXT, lease INTEGER, started REAL, until REAL, boot TEXT NOT NULL,
 quarantine INTEGER DEFAULT 0, execution INTEGER REFERENCES executions, event TEXT, event_type TEXT, seq INTEGER, finished REAL,
 PRIMARY KEY(operation,number));
CREATE INDEX dispatched ON attempts(execution) WHERE status='started';
CREATE INDEX active ON attempts(status,until);
CREATE TABLE evidence(
 id TEXT PRIMARY KEY, operation TEXT, number INTEGER, key TEXT,
 origin TEXT, outcome TEXT, proof TEXT, observed REAL,
 FOREIGN KEY(operation,number) REFERENCES attempts, UNIQUE(operation,number,key));


CREATE TABLE seats(id TEXT PRIMARY KEY, generation INTEGER DEFAULT 1, counter INTEGER DEFAULT 0,
 alias TEXT UNIQUE, number INTEGER UNIQUE, role TEXT, parent TEXT REFERENCES seats,
 execution INTEGER, started REAL, last_seen REAL, retired REAL, retired_through INTEGER DEFAULT 0, retired_by TEXT REFERENCES seats, wait_generation INTEGER DEFAULT 0,
 delivered INTEGER DEFAULT 0, gap TEXT, deaf_since REAL,
 auto_memberships TEXT, probed REAL NOT NULL DEFAULT 0);
CREATE TABLE threads(
 seat TEXT PRIMARY KEY REFERENCES seats, provider TEXT NOT NULL CHECK(provider<>''), thread TEXT NOT NULL,
 project TEXT NOT NULL DEFAULT '', availability TEXT, restriction TEXT,
 status TEXT NOT NULL DEFAULT 'unknown', settled INTEGER, settled_at TEXT, archived INTEGER,
 active_run TEXT, refreshed_at REAL, hint TEXT, wake_error TEXT, wake_boot TEXT, wake_until REAL,
 UNIQUE(provider,thread));
CREATE INDEX by_project ON threads(provider,project,refreshed_at);
CREATE TABLE thread_polls(provider TEXT NOT NULL, project TEXT NOT NULL, due REAL NOT NULL,
 delay INTEGER NOT NULL, PRIMARY KEY(provider,project));
CREATE VIEW presence AS
 SELECT s.*,e.instance,e.route,w.process,w.deadline,w.boot,
        t.provider,t.thread,t.status AS thread_status,t.availability,t.restriction,t.settled,t.settled_at,t.refreshed_at,t.active_run,t.hint,t.wake_error,t.wake_boot,t.wake_until
 FROM seats s LEFT JOIN executions e ON e.id=s.execution
 LEFT JOIN waits w ON w.seat=s.id LEFT JOIN threads t ON t.seat=s.id;
CREATE TABLE messages(id TEXT PRIMARY KEY, number INTEGER UNIQUE, topic TEXT, rev INTEGER);
CREATE INDEX conversation ON messages(topic,number);
CREATE TABLE revisions(
 subject TEXT REFERENCES messages, rev INTEGER, body TEXT REFERENCES files,
 event TEXT UNIQUE, type TEXT, seq INTEGER, PRIMARY KEY(subject,rev));
CREATE TABLE obligations(
 seat TEXT REFERENCES seats, subject TEXT, rev INTEGER,
 event TEXT UNIQUE, seq INTEGER, acknowledged TEXT, opened REAL, due REAL, expires REAL, shown_at REAL,
 urgent INTEGER DEFAULT 0, needs_response INTEGER DEFAULT 0, answered TEXT, closed TEXT, predecessor TEXT, closed_at REAL, PRIMARY KEY(seat,subject,rev),
 FOREIGN KEY(subject,rev) REFERENCES revisions);
CREATE TABLE obligation_reasons(
 event TEXT REFERENCES obligations(event) ON DELETE CASCADE, reason TEXT, closure TEXT,
 PRIMARY KEY(event,reason,closure));
CREATE INDEX inbox ON obligations(seat,acknowledged,seq);
CREATE TABLE assignments(id TEXT PRIMARY KEY, claimant TEXT REFERENCES seats, event TEXT,
 board TEXT, lane TEXT, role TEXT, creator TEXT REFERENCES seats, brief TEXT,
 status TEXT, created REAL, updated REAL, endpoint TEXT REFERENCES topics);
CREATE TABLE sources(id TEXT PRIMARY KEY, cursor INTEGER, complete INTEGER, due REAL);
CREATE TABLE observations(
 provider TEXT, host TEXT, resource TEXT, object TEXT, version TEXT,
 subject TEXT, event TEXT, observed REAL DEFAULT (unixepoch('subsec')), PRIMARY KEY(host,resource,object,version));
CREATE INDEX routed ON obligations(subject,rev);
CREATE TABLE executions(
 id INTEGER PRIMARY KEY, seat TEXT REFERENCES seats, generation INTEGER,
 instance TEXT, route TEXT, started REAL, dispatch TEXT, UNIQUE(seat,generation));
CREATE INDEX instance ON executions(instance,id);
CREATE INDEX route ON executions(route,id);
CREATE TABLE waits(
 seat TEXT PRIMARY KEY REFERENCES seats, execution INTEGER REFERENCES executions,
 generation INTEGER, token TEXT, process TEXT, boot TEXT, deadline REAL);
CREATE TABLE assignment_scopes(
 assignment TEXT REFERENCES assignments, topic TEXT, PRIMARY KEY(assignment,topic));
CREATE INDEX coverage ON assignment_scopes(topic,assignment);
CREATE TABLE pending_mail(
 assignment TEXT REFERENCES assignments, subject TEXT, rev INTEGER,
 PRIMARY KEY(assignment,subject), FOREIGN KEY(subject,rev) REFERENCES revisions);
CREATE INDEX pending_revision ON pending_mail(subject,rev);
CREATE TABLE assignment_changes(
 assignment TEXT REFERENCES assignments, event TEXT PRIMARY KEY, at REAL, status TEXT,
 previous TEXT REFERENCES seats, claimant TEXT REFERENCES seats, notify TEXT REFERENCES seats);
CREATE INDEX unseen_claims ON assignment_changes(notify,at) WHERE notify IS NOT NULL;
CREATE TABLE topics(
 id TEXT PRIMARY KEY, address TEXT UNIQUE, left_seat TEXT REFERENCES seats,
 right_seat TEXT REFERENCES seats, head TEXT, verdict TEXT, version INTEGER DEFAULT 0,
 ended_at REAL, checks_dirty INTEGER DEFAULT 0, last_checks TEXT);
CREATE TABLE label_links(topic TEXT, board TEXT, lane TEXT, PRIMARY KEY(topic,board,lane));
CREATE VIEW linked_topics AS SELECT * FROM topic_links UNION SELECT * FROM label_links;
CREATE TABLE topic_links(
 topic TEXT REFERENCES topics, board TEXT, lane TEXT, PRIMARY KEY(topic,board,lane));
CREATE TABLE mail(
 subject TEXT REFERENCES messages, rev INTEGER, author TEXT, title TEXT, kind TEXT,
 root TEXT, parent TEXT, created REAL, expires REAL, visibility TEXT, expired INTEGER DEFAULT 0, closed_at REAL,
 PRIMARY KEY(subject,rev), FOREIGN KEY(subject,rev) REFERENCES revisions);
CREATE INDEX replies ON mail(root,created);
CREATE INDEX asked ON mail(author,expires) WHERE kind='ask' AND expired=0;
CREATE INDEX expiry ON mail(expires) WHERE expired=0 AND closed_at IS NULL;
CREATE INDEX waiting_on ON obligations(seat,opened) WHERE closed IS NULL;
CREATE INDEX urgent_inbox ON obligations(seat,due,seq) WHERE urgent=1 AND closed IS NULL;
CREATE INDEX aged ON obligations(opened) WHERE closed IS NULL AND opened IS NOT NULL;
CREATE TABLE subscriptions(
 topic TEXT REFERENCES topics, seat TEXT REFERENCES seats, condition TEXT, baseline INTEGER,
 directive TEXT NOT NULL DEFAULT '', PRIMARY KEY(topic,seat,directive));
CREATE INDEX followed_by_seat ON subscriptions(seat,topic);
CREATE TABLE news(
 seat TEXT REFERENCES seats, topic TEXT REFERENCES topics, kind TEXT, summary TEXT,
 wake INTEGER NOT NULL, presented INTEGER DEFAULT 0, PRIMARY KEY(seat,topic,kind));

CREATE TABLE feeds(
 id TEXT PRIMARY KEY REFERENCES sources, spec TEXT NOT NULL, topic TEXT NOT NULL,
 cursor TEXT, observed REAL, coverage TEXT DEFAULT 'unknown', error TEXT, failures INTEGER DEFAULT 0);
CREATE INDEX subscribed ON feeds(topic);
CREATE TABLE facts(
 provider TEXT,host TEXT,resource TEXT,object TEXT,topic TEXT,updated TEXT,version TEXT,
 kind TEXT,details TEXT,subject TEXT,seen REAL,deleted INTEGER DEFAULT 0,
 PRIMARY KEY(host,resource,object));
CREATE INDEX by_topic ON facts(topic,kind);
CREATE TABLE mirrors(
 operation TEXT PRIMARY KEY REFERENCES outbox, remote_id TEXT NOT NULL);
CREATE INDEX mirrored ON mirrors(remote_id);

CREATE TABLE boards(id TEXT PRIMARY KEY, creator TEXT, created REAL);
CREATE TABLE memberships(seat TEXT REFERENCES seats, board TEXT, lane TEXT, PRIMARY KEY(seat,board,lane));
CREATE TABLE directive_pages(
 subject TEXT PRIMARY KEY REFERENCES messages, cursor INTEGER, last INTEGER, due REAL);
CREATE INDEX open_revision ON obligations(subject,rev) WHERE closed IS NULL;
CREATE VIEW current_obligations AS
 SELECT o.* FROM obligations o JOIN messages m ON m.id=o.subject AND m.rev=o.rev;
CREATE VIEW members AS
 SELECT seat,board,lane FROM memberships
 UNION ALL SELECT claimant,board,lane FROM assignments WHERE status='claimed';
CREATE TABLE directives(
 subject TEXT, rev INTEGER, board TEXT, lane TEXT, scope TEXT, kind TEXT, code TEXT,
 author TEXT REFERENCES seats, answer TEXT, answer_rev INTEGER, event TEXT UNIQUE,
 PRIMARY KEY(subject,rev), FOREIGN KEY(subject,rev) REFERENCES revisions);
CREATE VIEW active_directives AS
 SELECT d.*,m.number FROM directives d JOIN messages m ON m.id=d.subject AND m.rev=d.rev WHERE d.kind!='resume';
CREATE INDEX board_directives ON directives(board,kind,scope);
CREATE TABLE overrides(event TEXT PRIMARY KEY, command TEXT, kind TEXT, scope TEXT, holder TEXT,
 generation INTEGER, subject TEXT, attempt TEXT, actor TEXT, operator INTEGER);
CREATE TABLE merge_locks(board TEXT PRIMARY KEY, generation INTEGER, holder TEXT, execution INTEGER,
 subject TEXT, operation TEXT UNIQUE, boot TEXT, deadline REAL, dispatched INTEGER);
CREATE TABLE actions(id TEXT PRIMARY KEY, board TEXT, subject TEXT, action TEXT, provider TEXT, resource TEXT,
 head TEXT, target TEXT, generation INTEGER, bypass INTEGER, actor TEXT, created REAL, inspect_due REAL, inspections INTEGER DEFAULT 0,mismatched_target TEXT);
CREATE INDEX actions_subject ON actions(subject);
CREATE INDEX actions_board ON actions(board,created);
CREATE INDEX foreground_subject ON actions(provider,resource,action);
CREATE TABLE workflow(event TEXT PRIMARY KEY, topic TEXT, head TEXT, kind TEXT, detail TEXT, actor TEXT,
 at REAL, operation TEXT,category TEXT);
CREATE INDEX workflow_topic ON workflow(topic,head);
CREATE INDEX workflow_operation ON workflow(operation);
CREATE TABLE issue_links(pr TEXT, issue TEXT, PRIMARY KEY(pr,issue));

CREATE TABLE maintenance(id INTEGER PRIMARY KEY CHECK(id=1), swept REAL, backed REAL, retire_cursor INTEGER, probe_due REAL);
INSERT INTO maintenance VALUES(1,unixepoch(),unixepoch(),0,0);
CREATE INDEX bodies_due ON mail(closed_at) WHERE closed_at IS NOT NULL;
CREATE INDEX attachments_due ON files(created) WHERE kind='attachment' AND retired IS NULL;
CREATE INDEX obligation_expiry ON obligations(expires) WHERE closed IS NULL;
CREATE INDEX obligation_history ON obligations(closed_at) WHERE closed_at IS NOT NULL;
CREATE INDEX delivery_history ON outbox(finished) WHERE finished IS NOT NULL;
CREATE INDEX attempt_history ON attempts(finished) WHERE finished IS NOT NULL;
CREATE INDEX import_history ON observations(observed) WHERE observed IS NOT NULL;
CREATE INDEX active_roster ON seats(retired) WHERE retired IS NULL;
CREATE INDEX active_children ON seats(parent) WHERE retired IS NULL;
CREATE INDEX idle_probe ON seats(max(last_seen,probed)) WHERE retired IS NULL AND execution IS NOT NULL;
CREATE INDEX unresolved ON attempts(execution) WHERE status IN ('started','uncertain') OR quarantine;
CREATE INDEX unsettled ON outbox(seat) WHERE quarantine OR (stop IS NULL AND status NOT IN ('confirmed','rejected'));
CREATE INDEX fences ON executions(started) WHERE route IS NOT NULL;
CREATE TRIGGER closed AFTER UPDATE OF closed ON obligations WHEN NEW.closed IS NOT NULL AND OLD.closed IS NULL BEGIN
 UPDATE obligations SET closed_at=unixepoch('subsec') WHERE rowid=NEW.rowid;
 UPDATE mail SET closed_at=unixepoch('subsec') WHERE subject=NEW.subject AND rev=NEW.rev AND closed_at IS NULL
 AND NOT EXISTS(SELECT 1 FROM pending_mail WHERE subject=NEW.subject AND rev=NEW.rev)
 AND NOT EXISTS(SELECT 1 FROM obligations WHERE subject=NEW.subject AND rev=NEW.rev AND closed IS NULL);
END;
CREATE TRIGGER delivered AFTER UPDATE OF status,stop ON outbox
 WHEN NEW.status IN ('confirmed','rejected') OR NEW.stop IN ('resolved','expired') BEGIN
 UPDATE outbox SET finished=unixepoch('subsec') WHERE id=NEW.id;
END;
CREATE TRIGGER settled AFTER UPDATE OF status ON attempts
 WHEN NEW.status IN ('confirmed','rejected','absent','resolved') BEGIN
 UPDATE attempts SET finished=unixepoch('subsec') WHERE rowid=NEW.rowid;
END;
CREATE INDEX execution_owner ON seats(execution);
CREATE INDEX execution_attempts ON attempts(execution);
CREATE INDEX active_claims ON assignments(claimant) WHERE status='claimed';
CREATE INDEX claims_by_seat ON assignments(claimant,status);
CREATE INDEX delivery_by_seat ON outbox(seat,status);

CREATE TRIGGER restored_obligation AFTER UPDATE OF closed ON obligations WHEN OLD.closed IS NOT NULL AND NEW.closed IS NULL BEGIN
 UPDATE obligations SET closed_at=NULL WHERE rowid=NEW.rowid;
 UPDATE mail SET closed_at=NULL WHERE subject=NEW.subject AND rev=NEW.rev AND expired=0;
END;
CREATE INDEX expired_delivery ON outbox(id) WHERE stop='expired';
