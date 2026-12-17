
CREATE TABLE profile_snapshots(
 id TEXT PRIMARY KEY, config_hash TEXT NOT NULL, engine_version TEXT NOT NULL, config_json TEXT NOT NULL);
CREATE TABLE sessions(
 id TEXT PRIMARY KEY, profile_id TEXT NOT NULL REFERENCES profile_snapshots(id),
 instance_id TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT,
 client TEXT NOT NULL, mode TEXT NOT NULL, source_name TEXT NOT NULL, state TEXT NOT NULL,
 archive_status TEXT NOT NULL CHECK(archive_status IN ('active','closed','interrupted')),
 close_reason TEXT, latest_generation INTEGER NOT NULL DEFAULT 0,
 last_event_seq INTEGER NOT NULL DEFAULT 0, recording_json TEXT NOT NULL, partial INTEGER NOT NULL DEFAULT 0);
CREATE TABLE sources(
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL UNIQUE REFERENCES sessions(id),
 kind TEXT NOT NULL, source_name TEXT NOT NULL, signature_json TEXT NOT NULL,
 signature_kind TEXT NOT NULL, requested_track INTEGER);
CREATE TABLE generations(
 session_id TEXT NOT NULL REFERENCES sessions(id), generation INTEGER NOT NULL,
 source_id TEXT NOT NULL REFERENCES sources(id), audio_stream_index INTEGER,
 start_s REAL NOT NULL, parent_generation INTEGER, reason TEXT NOT NULL,
 started_at TEXT NOT NULL, ended_at TEXT, archive_status TEXT NOT NULL,
 snapshot_json TEXT NOT NULL,
 PRIMARY KEY(session_id,generation),
 FOREIGN KEY(session_id,parent_generation) REFERENCES generations(session_id,generation));
CREATE TABLE utterances(
 session_id TEXT NOT NULL, utterance_id TEXT NOT NULL, origin_generation INTEGER NOT NULL,
 start_s REAL NOT NULL, end_s REAL NOT NULL, source_json TEXT NOT NULL,
 PRIMARY KEY(session_id,utterance_id),
 FOREIGN KEY(session_id,origin_generation) REFERENCES generations(session_id,generation));
CREATE TABLE generation_utterances(
 session_id TEXT NOT NULL, generation INTEGER NOT NULL, utterance_id TEXT NOT NULL,
 current_revision_id TEXT,
 PRIMARY KEY(session_id,generation,utterance_id),
 FOREIGN KEY(session_id,generation) REFERENCES generations(session_id,generation),
 FOREIGN KEY(session_id,utterance_id) REFERENCES utterances(session_id,utterance_id),
 FOREIGN KEY(current_revision_id) REFERENCES replica_revisions(id));
CREATE TABLE replica_revisions(
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL, generation INTEGER NOT NULL,
 utterance_id TEXT NOT NULL, revision_no INTEGER NOT NULL, created_at TEXT NOT NULL,
 content_hash TEXT NOT NULL, data_json TEXT NOT NULL,
 UNIQUE(session_id,utterance_id,revision_no),
 FOREIGN KEY(session_id,generation,utterance_id)
 REFERENCES generation_utterances(session_id,generation,utterance_id));
CREATE TABLE events(
 session_id TEXT NOT NULL REFERENCES sessions(id), event_seq INTEGER NOT NULL,
 generation INTEGER, recorded_at TEXT NOT NULL, stage TEXT, event_kind TEXT NOT NULL,
 state TEXT, reason TEXT,
 PRIMARY KEY(session_id,event_seq),
 FOREIGN KEY(session_id,generation) REFERENCES generations(session_id,generation));
CREATE INDEX session_order ON sessions(started_at DESC,id DESC);
CREATE INDEX revision_lookup ON replica_revisions(session_id,utterance_id,revision_no DESC);

CREATE TABLE operations(
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
 generation INTEGER NOT NULL, input_generation INTEGER NOT NULL, kind TEXT NOT NULL, stage TEXT NOT NULL,
 started_at TEXT NOT NULL, ended_at TEXT, duration_ms REAL, status TEXT NOT NULL,
 error_type TEXT, reason_code TEXT, related_ids_json TEXT NOT NULL, details_json TEXT,
 UNIQUE(session_id,id), FOREIGN KEY(session_id,generation) REFERENCES generations(session_id,generation));
CREATE TABLE operation_utterances(
 operation_id TEXT NOT NULL, session_id TEXT NOT NULL, generation INTEGER NOT NULL,
 utterance_id TEXT NOT NULL, revision_id TEXT,
 PRIMARY KEY(operation_id,generation,utterance_id),
 FOREIGN KEY(session_id,operation_id) REFERENCES operations(session_id,id),
 FOREIGN KEY(session_id,generation,utterance_id) REFERENCES generation_utterances(session_id,generation,utterance_id),
 FOREIGN KEY(revision_id) REFERENCES replica_revisions(id));
CREATE TABLE operation_events(
 session_id TEXT NOT NULL,event_seq INTEGER NOT NULL,operation_id TEXT NOT NULL,
 PRIMARY KEY(session_id,event_seq),
 FOREIGN KEY(session_id,event_seq) REFERENCES events(session_id,event_seq),
 FOREIGN KEY(session_id,operation_id) REFERENCES operations(session_id,id));
CREATE INDEX operation_session ON operations(session_id,generation,started_at);

CREATE TABLE archive_artifacts(
 id TEXT PRIMARY KEY,session_id TEXT NOT NULL REFERENCES sessions(id),generation INTEGER NOT NULL,
 utterance_id TEXT,revision_id TEXT,stage TEXT NOT NULL,object_ref TEXT,
 size_bytes INTEGER,sha256 TEXT,offset_s REAL NOT NULL,duration_s REAL NOT NULL,
 sample_rate INTEGER,channels INTEGER,availability TEXT NOT NULL,reason TEXT,created_at TEXT NOT NULL,
 FOREIGN KEY(session_id,generation) REFERENCES generations(session_id,generation),
 FOREIGN KEY(session_id,generation,utterance_id) REFERENCES generation_utterances(session_id,generation,utterance_id),
 FOREIGN KEY(revision_id) REFERENCES replica_revisions(id));
CREATE TABLE archive_artifact_replicas(
 artifact_id TEXT NOT NULL REFERENCES archive_artifacts(id),revision_id TEXT NOT NULL REFERENCES replica_revisions(id),
 PRIMARY KEY(artifact_id,revision_id));
CREATE INDEX archive_scope ON archive_artifacts(session_id,generation,stage);

CREATE TABLE operation_context(
 operation_id TEXT PRIMARY KEY,session_id TEXT NOT NULL,parent_id TEXT,node TEXT,attempt INTEGER CHECK(attempt>0),checks_json TEXT,
 FOREIGN KEY(session_id,operation_id) REFERENCES operations(session_id,id),
 FOREIGN KEY(session_id,parent_id) REFERENCES operations(session_id,id));

CREATE TABLE experiments(
 id TEXT PRIMARY KEY, created_at TEXT NOT NULL, idempotency_key TEXT UNIQUE,
 request_sha256 TEXT NOT NULL, conditions_json TEXT NOT NULL, conditions_sha256 TEXT NOT NULL);
CREATE INDEX experiment_order ON experiments(created_at DESC,id DESC);

PRAGMA user_version=5;
