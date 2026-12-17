"""Check the session filter before sending a history snapshot to Grafana."""
from contextlib import closing
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parents[1] / "infra" / "observability" / "replay.py"


class ReplayTests(unittest.TestCase):
    def test_only_omitting_the_filter_selects_all_sessions(self):
        with patch.object(sys, "path", sys.path.copy()):
            collect = runpy.run_path(str(SCRIPT))["collect"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "archive.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript((HERE / "history-v5.sql").read_text(encoding="utf-8"))
                for sid in ("a" * 32, "b" * 32):
                    db.execute("""INSERT INTO sessions
                        (id,profile_id,instance_id,started_at,client,mode,source_name,state,archive_status,recording_json)
                        VALUES (?, 'p', 'i', '2026-01-01', 'test', 'file', 'private', 'done', 'closed', '{}')""", (sid,))
                    db.execute("""INSERT INTO operations
                        (id,session_id,generation,input_generation,kind,stage,started_at,ended_at,duration_ms,status,related_ids_json)
                        VALUES (?, ?, 1, 1, 'test', 'test', '2026-01-01', '2026-01-01', 0, 'succeeded', '[]')""", (sid, sid))
            self.assertEqual(len(collect(path)[0]), 2)
            self.assertEqual([row["sid"] for row in collect(path, "a" * 32)[0]], ["a" * 32])
            for blank in ("", "  "):
                with self.subTest(blank=blank), self.assertRaisesRegex(ValueError, "session"):
                    collect(path, blank)
