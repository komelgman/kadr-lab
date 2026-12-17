"""Preserve the schema of archived scene-experiment/1 data during upgrades."""
SCHEMA = """
CREATE TABLE experiments(
 id TEXT PRIMARY KEY, created_at TEXT NOT NULL, idempotency_key TEXT UNIQUE,
 request_sha256 TEXT NOT NULL, conditions_json TEXT NOT NULL, conditions_sha256 TEXT NOT NULL);
CREATE INDEX experiment_order ON experiments(created_at DESC,id DESC);
"""

EXECUTION_SCHEMA="""
CREATE TABLE experiment_executions(
 experiment_id TEXT PRIMARY KEY REFERENCES experiments(id),
 session_id TEXT NOT NULL UNIQUE REFERENCES sessions(id), started_at TEXT NOT NULL, snapshot_json TEXT NOT NULL);
"""
