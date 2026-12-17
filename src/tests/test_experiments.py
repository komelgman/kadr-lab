"""Prepared experiments persist real conditions without running inference."""
import concurrent.futures
from contextlib import closing
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from engine.audio_translation.history.store import HistoryStore, HistoryError, packed
from engine.server import create_server


class NoInference:
    def close(self):pass

    def history_configuration(self):
        return dict(model_revisions=dict(status='exact_weight_hashes_unavailable'), api_key='PRIVATE-KEY')

    def __getattr__(self, name):
        raise AssertionError('Preparing or reading an experiment must not call '+name)




class ExperimentMigrationTests(unittest.TestCase):
    def test_failed_migration_rolls_back_schema_and_preserves_old_tables(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            with closing(sqlite3.connect(root/'history.sqlite3')) as db:
                db.executescript(Path(__file__).with_name('history-v4.sql').read_text(encoding='utf-8'))
            with patch('engine.audio_translation.history.store.EXPERIMENT_SCHEMA','CREATE TABLE experiments(id TEXT); INVALID SQL;'):
                with self.assertRaises(sqlite3.Error):HistoryStore(root)
            with closing(sqlite3.connect(root/'history.sqlite3')) as db:
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],4)
                self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='experiments'").fetchone())
                self.assertIsNotNone(db.execute("SELECT name FROM sqlite_master WHERE name='sessions'").fetchone())

    def test_version_four_history_survives_transactional_migration(self):
        fixture=Path(__file__).with_name('history-v4.sql')
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            with closing(sqlite3.connect(root/'history.sqlite3')) as db:
                db.executescript(fixture.read_text(encoding='utf-8'))
                db.execute('INSERT INTO profile_snapshots VALUES(?,?,?,?)',('p','hash','0.6',json.dumps(dict(profile=dict(id='ru-single-voice',version='1')))))
                db.execute("INSERT INTO sessions(id,profile_id,instance_id,started_at,client,mode,source_name,state,archive_status,recording_json) VALUES('old','p','i','2026-01-01','lab','playback','old.mp4','ready','closed','{}')")
                db.commit()
            history=HistoryStore(root)
            try:
                self.assertEqual(history.connection.execute('PRAGMA user_version').fetchone()[0],7)
                self.assertEqual(history.connection.execute('SELECT source_name FROM sessions').fetchone()[0],'old.mp4')
                self.assertEqual(history.connection.execute('PRAGMA foreign_key_check').fetchall(),[])
                self.assertEqual(history.connection.execute('SELECT COUNT(*) FROM experiments').fetchone()[0],0)
            finally:history.close()


if __name__=='__main__':unittest.main()
