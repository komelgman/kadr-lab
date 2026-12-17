"""A non-lab client, operation recovery and pre-audio schema migration."""
import json,sqlite3,subprocess,sys,tempfile,unittest
from pathlib import Path
from test_history_engine import HistoryEngineTests
from engine.audio_translation.sessions import SessionStore
from engine.audio_translation.history.store import HistoryStore

class DiagnosticTests(HistoryEngineTests):
    def test_non_lab_playback_client_is_recorded_and_found_after_restart(self):
        payload=self.payload(False);payload['client']='kadr'
        sid=self.store.create(payload)['session_id'];self.ready(sid)
        self.store.cancel(sid);self.restart()
        result=self.store.sessions({'client':'kadr'})['items']
        self.assertEqual(result[0]['session_id'],sid)
        self.assertEqual(self.store.snapshot(sid)['client'],'kadr')

    def test_history_index_has_frozen_engine_profile_and_archive_filter(self):
        sid=self.created();self.store.cancel(sid)
        item=self.store.sessions()['items'][0]
        self.assertEqual(item['engine_version'],self.store.history.snapshot(sid)['profile_snapshot']['engine_version'])
        self.assertEqual(item['profile']['id'],'ru-single-voice-react')
        self.assertEqual(self.store.sessions({'archive_status':'closed'})['items'][0]['session_id'],sid)

    def test_safe_failure_reason_keeps_typed_cause_without_raw_exception(self):
        from engine.audio_translation.sessions import APIError
        sid=self.created(False);recorder=self.store.recorder(self.store.jobs[sid])
        with self.assertRaises(APIError):
            with recorder.operation('model.probe','recognition'):
                raise APIError('PRIVATE-EXCEPTION',422,'invalid_stream')
        calls=[r['operation'] for r in self.store.trace(sid)['items'] if r.get('operation',{}).get('kind')=='model.probe']
        self.assertEqual(calls[-1]['reason_code'],'invalid_stream')
        self.assertNotIn('PRIVATE-EXCEPTION',str(calls))

    def test_schema_two_operations_survive_audio_migration(self):
        sid=self.created();self.store.cancel(sid);self.store.close()
        database=self.root/'history/history.sqlite3'
        from contextlib import closing
        with closing(sqlite3.connect(database)) as db:
            before=db.execute('SELECT COUNT(*) FROM operations').fetchone()[0]
            db.execute('DROP TABLE operation_windows')
            db.execute('DROP TABLE experiment_executions');db.execute('DROP TABLE experiments');db.execute('DROP TABLE operation_context');db.execute('DROP TABLE archive_artifact_replicas');db.execute('DROP TABLE archive_artifacts');db.execute('PRAGMA user_version=2');db.commit()
        self.restart()
        self.assertEqual(self.store.history.connection.execute('SELECT COUNT(*) FROM operations').fetchone()[0],before)
        self.assertTrue(self.store.trace(sid)['items'])

class AbruptExitTests(unittest.TestCase):
    def test_real_process_exit_marks_the_running_operation_interrupted_without_reinference(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            code='''
import sys,os
from pathlib import Path
sys.path[:0]=[str(Path.cwd()),str(Path.cwd()/'tests')]
from test_processing import FakePipeline
from engine.audio_translation.sessions import SessionStore
root=Path(sys.argv[1]);source=root/'source.mp4';source.write_bytes(b'video')
pipeline=FakePipeline();pipeline.gate.clear();store=SessionStore(root/'sessions',pipeline)
store.create(dict(client='lab',mode='playback',source=dict(kind='file',path=str(source)),profile=dict(id='ru-single-voice-react',version='5'),range=dict(from_s=0,to_s=4)))
assert pipeline.entered.wait(5)
os._exit(7)
'''
            result=subprocess.run([sys.executable,'-B','-X','utf8','-c',code,str(root)],cwd=Path(__file__).resolve().parents[1],capture_output=True,timeout=12)
            self.assertEqual(result.returncode,7,result.stderr.decode(errors='replace'))
            history=HistoryStore(root/'history')
            try:
                item=history.sessions({'archive_status':'interrupted'})['items'][0]
                self.assertEqual(item['history_status'],'partial')
                snapshot=history.snapshot(item['session_id']);self.assertTrue(snapshot['read_only']);self.assertEqual(snapshot['utterances'],[])
                ops=[r['operation'] for r in history.details.records(item['session_id'])['items'] if r.get('operation')]
                self.assertTrue(any(r['status']=='interrupted' for r in ops))
            finally:history.close()

def load_tests(loader,tests,pattern):
    suite=unittest.TestSuite(DiagnosticTests(name) for name in DiagnosticTests.__dict__ if name.startswith('test_'))
    suite.addTests(loader.loadTestsFromTestCase(AbruptExitTests));return suite
