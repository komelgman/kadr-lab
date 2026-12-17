"""Regressions reproduced by the independent Slice6.1 review."""
from contextlib import closing
import concurrent.futures
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from engine.audio_translation.history.store import HistoryStore, HistoryError, SCHEMA_5
from engine.server import create_server
from lab.adapters.engine import EngineClient
import test_experiments as fixtures




class ReviewSchemaTests(unittest.TestCase):
    def test_unknown_unique_constraints_are_refused_before_migration_or_recovery(self):
        fixture=Path(__file__).with_name('history-v4.sql').read_text(encoding='utf-8')
        variants=[(4,fixture.replace('session_id TEXT NOT NULL UNIQUE','session_id TEXT NOT NULL')),
                  (5,SCHEMA_5.replace('idempotency_key TEXT UNIQUE','idempotency_key TEXT'))]
        for version,schema in variants:
            with self.subTest(version=version),tempfile.TemporaryDirectory() as temp:
                root=Path(temp);path=root/'history.sqlite3'
                with closing(sqlite3.connect(path)) as db:db.executescript(schema+f'\nPRAGMA user_version={version};')
                before=hashlib.sha256(path.read_bytes()).hexdigest();opened=None
                try:
                    with self.assertRaises(HistoryError) as error:opened=HistoryStore(root)
                    self.assertEqual(error.exception.code,'history_schema_unsupported')
                    self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),before)
                finally:
                    if opened:opened.close()


if __name__=='__main__':unittest.main()
