"""Actual operation records, privacy, batch ownership and schema migration."""
import json,sqlite3,tempfile,unittest,base64
from pathlib import Path
from unittest.mock import patch
from test_history_engine import HistoryEngineTests
from test_processing import FakePipeline
from engine.audio_translation.sessions import SessionStore,APIError
from engine.audio_translation.history.store import HistoryStore,HistoryError

class TraceTests(HistoryEngineTests):

    def test_obs_child_005_failed_model_call_inherits_the_tool_utterance(self):
        sid=self.created(False)
        recorder=self.store.recorder(self.store.jobs[sid])
        with recorder.operation('tool.extract_facts','translation',['u1']):
            with self.assertRaises(TimeoutError):
                with recorder.operation('llm.semantic_context','translation'):
                    raise TimeoutError()
        with recorder.operation('llm.semantic_context','translation'):
            pass
        recorder.bind()
        items=self.store.trace(sid,{'utterance_id':'u1'})['items']
        events=[r for r in items if r['operation']['kind']=='llm.semantic_context']
        self.assertEqual([r['event'] for r in events],['operation.started','operation.failed','operation.bound'])
        calls=[r['operation'] for r in events]
        self.assertEqual(len({c['id'] for c in calls}),1)
        self.assertEqual({c['status'] for c in calls},{'failed'})
        self.assertEqual(calls[0]['utterance_ids'],['u1'])

    def test_automatic_diagnostics_counts_operations_once_and_separates_deadlines(self):
        sid=self.created(True)
        recorder=self.store.recorder(self.store.jobs[sid])
        for start in range(6):
            # OBS-ORDER-001. Equal clock ticks and IDs in reverse lexical order.
            with patch('engine.audio_translation.history.trace.uuid.uuid4') as random_id,self.assertRaises(TimeoutError):
                random_id.return_value.hex=f'{6-start:032x}'
                with recorder.operation('chunk.v5_recognition','recognition',parameters=dict(from_s=start,to_s=start+1)):
                    raise TimeoutError('PRIVATE-FAULT')
        with self.store.history.transaction() as db:
            db.execute("UPDATE operations SET started_at='2026-12-12T00:00:00.000+00:00' WHERE session_id=? AND status='failed'",(sid,))
        with self.assertRaises(InterruptedError):
            with recorder.operation('tool.translate','translation'):
                raise InterruptedError()
        self.store.cancel(sid)
        self.restart()
        report=self.store.diagnostics(sid,1)
        self.assertEqual(len(report['groups']),1)
        group=report['groups'][0]
        self.assertEqual((group['signal'],group['count']),('operation_failed',6))
        self.assertEqual(len(group['examples']),5)
        self.assertEqual(group['examples'][0]['media_range'],dict(from_s=0.,to_s=1.))
        self.assertEqual([v['media_range']['from_s'] for v in group['examples']],list(range(5)))
        self.assertNotIn('PRIVATE',repr(report))
        self.assertEqual(report['cancelled_operations'],1)
        with self.assertRaises(APIError):self.store.diagnostics(sid,99)

    def test_repeated_windows_do_not_leak_across_generations_or_sessions(self):
        first=self.created(False)
        self.store.cancel(first)
        sid=self.created(False)
        history=self.store.history
        history.record(sid,dict(state='ready',generation=2,utterances=[]),'seek')
        for generation in (1,2):
            recorder=self.store.recorder(self.store.jobs[sid],generation)
            with recorder.operation('chunk.prepare','recognition',parameters=dict(from_s=20,to_s=24)):
                pass
            for invalid in (dict(from_s=True,to_s=24),dict(from_s=21,to_s=float('inf'))):
                with recorder.operation('chunk.prepare','recognition',parameters=invalid):
                    pass
            with recorder.operation('llm.chat','translation',parameters=dict(from_s=20,to_s=24)):
                pass
        for generation in (1,2):
            filters=dict(from_s=21,to_s=22,generation=generation)
            ops=[item['operation'] for item in self.store.trace(sid,filters)['items']]
            self.assertEqual(len(ops),2)
            self.assertEqual({op['generation'] for op in ops},{generation})
            self.assertEqual({op['kind'] for op in ops},{'chunk.prepare'})
        self.assertEqual(self.store.trace(first,dict(from_s=21,to_s=22))['items'],[])

    def test_obs_window_001_pre_asr_timeout_survives_restart_without_payload(self):
        """OBS-WINDOW-001. Keep window bounds when the recognizer times out."""
        sid=self.created(False)
        recorder=self.store.recorder(self.store.jobs[sid])
        with self.assertRaises(TimeoutError):
            with recorder.operation('chunk.v5_recognition','recognition',
                                    parameters=dict(from_s=10.,to_s=14.,secret='PRIVATE-WINDOW')):
                raise TimeoutError()
        self.store.cancel(sid)
        self.restart()

        def windows(start,end):
            filters=dict(from_s=start,to_s=end,limit=1,generation=1)
            found=[]
            while True:
                page=self.store.trace(sid,filters)
                for event in page['items']:
                    op=event.get('operation',{})
                    if op.get('kind')=='chunk.v5_recognition':
                        found.append(op)
                if not page['next_cursor']:
                    return found
                filters['cursor']=page['next_cursor']

        hits=windows(12,13)
        self.assertEqual(len(hits),2)  # start and finish of the same operation
        self.assertEqual(len({op['id'] for op in hits}),1)
        self.assertEqual(hits[0]['status'],'failed')
        self.assertEqual(hits[0]['media_range'],dict(from_s=10.,to_s=14.))
        self.assertEqual(hits[0]['utterance_ids'],[])
        self.assertIsNone(hits[0]['details'])
        self.assertEqual(windows(9,10)+windows(14,15),[])
        self.assertNotIn('PRIVATE-WINDOW',json.dumps(self.store.trace(sid,{})))

    # Reuse setup/helpers, not the inherited test cases (loader below uses this class only).
    def test_stage_records_survive_restart_and_explain_failure(self):
        sid=self.created();self.pipe.translation_error=True
        self.store.process(sid,dict(stage='translation'));self.ready(sid);self.store.cancel(sid);self.restart()
        self.assertTrue(hasattr(self.store,'trace'),'trace API missing')
        items=self.store.trace(sid,{})['items']
        self.assertTrue(any(r.get('operation',{}).get('status')=='failed' for r in items))
        self.assertEqual([r['event_seq'] for r in items],sorted(r['event_seq'] for r in items))
        self.assertEqual(self.store.current,None)

    def test_batched_calls_link_all_rows_and_freeze_actual_details(self):
        import engine.audio_translation.history.trace as trace
        sid=self.created(True)
        # A new session may select detailed recording; it stays immutable afterward.
        self.store.cancel(sid)
        payload=self.payload(True);payload['recording']['save_inputs']=True
        sid=self.store.create(payload)['session_id'];self.ready(sid)
        recorder=self.store.recorder(self.store.jobs[sid])
        with recorder.operation('llm.chat','translation',['u1'],input={'lines':['ACTUAL-INPUT']},instructions='ACTUAL-SYSTEM') as op:
            op.raw='RAW-REPLY';op.result={'lines':['PARSED-REPLY']}
        recorder.bind(1)
        self.store.cancel(sid);self.restart()
        items=self.store.trace(sid,{'utterance_id':'u1'})['items']
        calls=[r['operation'] for r in items if r.get('operation',{}).get('kind')=='llm.chat']
        self.assertTrue(calls);call=calls[-1]
        self.assertEqual(call['details']['instructions'],'ACTUAL-SYSTEM')
        self.assertEqual(call['details']['raw_response'],'RAW-REPLY')
        self.assertEqual(call['utterance_ids'],['u1'])

    def test_transport_records_exact_http_input_and_raw_response(self):
        from test_translation import ChatTransportTests
        from engine.audio_translation.translation.transport import openai_chat
        server=ChatTransportTests();server.setUp();self.addCleanup(server.tearDown)
        payload=self.payload(True);payload['recording']['save_inputs']=True
        sid=self.store.create(payload)['session_id'];self.ready(sid)
        recorder=self.store.recorder(self.store.jobs[sid])
        value=openai_chat(server.url,'model','ACTUAL-SYSTEM',{'lines':[{'id':1,'text':'source'}]},{'type':'object'},lambda:None,lambda:None,trace=recorder,utterance_ids=['u1'])
        recorder.bind(1)
        operations=[r['operation'] for r in self.store.trace(sid,{'utterance_id':'u1'})['items'] if r.get('operation',{}).get('kind')=='llm.chat']
        self.assertEqual(operations[-1]['details']['input'],server.received[0][1])
        self.assertIn('choices',operations[-1]['details']['raw_response'])
        self.assertEqual(operations[-1]['details']['result'],value)

    def test_recording_disabled_never_persists_model_payloads(self):
        import engine.audio_translation.history.trace
        sid=self.created(False);recorder=self.store.recorder(self.store.jobs[sid])
        with recorder.operation('llm.chat','translation',['u1'],input={'private':'PRIVATE-INPUT'},instructions='PRIVATE-PROMPT') as op:
            op.raw='PRIVATE-RAW';op.result='PRIVATE-PARSED'
        recorder.bind(1);self.store.cancel(sid);self.store.close()
        content=b''.join(p.read_bytes() for p in self.root.rglob('*') if p.is_file() and p!=self.source)
        for value in ('PRIVATE-INPUT','PRIVATE-PROMPT','PRIVATE-RAW','PRIVATE-PARSED'):self.assertNotIn(value.encode(),content)

    def test_inputs_require_explicit_text_permission(self):
        payload=self.payload(False);payload['recording']['save_inputs']=True
        with self.assertRaises(ValueError) as error:self.store.create(payload)
        self.assertIn('текст',str(error.exception).lower())

    def test_big_generation_is_a_typed_error(self):
        sid=self.created();self.store.cancel(sid);self.restart()
        with self.assertRaises(APIError) as error:self.store.snapshot(sid,2**63)
        self.assertEqual(error.exception.status,422)

    def test_tampered_cursor_position_is_rejected(self):
        self.created();self.created()
        cursor=self.store.sessions({'limit':1})['next_cursor'];body=json.loads(base64.urlsafe_b64decode(cursor))
        body.update(time='!',id='');bad=base64.urlsafe_b64encode(json.dumps(body).encode()).decode()
        with self.assertRaises(APIError) as error:self.store.sessions({'limit':1,'cursor':bad})
        self.assertEqual(error.exception.code,'invalid_cursor')

    def test_trace_selector_rejects_foreign_revision_and_cross_mode(self):
        sid=self.created();other=self.created()
        self.assertTrue(hasattr(self.store,'trace'),'trace API missing')
        with self.assertRaises(APIError):self.store.trace(sid,{'revision_id':'a'*32})
        with self.assertRaises(APIError):self.store.trace(sid,{'utterance_id':'u1','from_s':'1','to_s':'2'})

class MigrationTests(unittest.TestCase):
    def test_v6_without_window_data_is_upgraded(self):
        from contextlib import closing
        from engine.audio_translation.history.store import SCHEMA_6
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            with closing(sqlite3.connect(root/'history.sqlite3')) as db:
                db.executescript(SCHEMA_6+'PRAGMA user_version=6;')
            with closing(HistoryStore(root)) as history:
                self.assertEqual(history.connection.execute('PRAGMA user_version').fetchone()[0],7)
                self.assertEqual(history.connection.execute('SELECT * FROM operation_windows').fetchall(),[])
                self.assertEqual(history.connection.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_version_one_history_is_migrated_without_losing_a_session(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);sid='a'*32
            from contextlib import closing
            config=json.dumps(dict(profile=dict(id='ru-single-voice',version='1'),recording=dict(save_text=False,save_inputs=False,save_stage_audio=[])))
            with closing(sqlite3.connect(root/'history.sqlite3')) as db:
                db.executescript((Path(__file__).parent/'history-v1.sql').read_text(encoding='utf-8'))
                db.execute('INSERT INTO profile_snapshots VALUES(?,?,?,?)',('p','hash','0.2',config))
                db.execute('INSERT INTO sessions(id,profile_id,instance_id,started_at,client,mode,source_name,state,archive_status,recording_json,latest_generation) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(sid,'p','old','2026-01-01T00:00:00+00:00','lab','playback','old.mp4','ready','closed','{}',1))
                db.execute('INSERT INTO sources VALUES(?,?,?,?,?,?,?)',('src',sid,'file','old.mp4','[]','file_metadata',None))
                db.execute('INSERT INTO generations VALUES(?,?,?,?,?,?,?,?,?,?,?)',(sid,1,'src',None,0,None,'opened','2026-01-01T00:00:00+00:00',None,'closed',json.dumps(dict(source_name='old.mp4',utterances=[]))))
                db.execute('PRAGMA user_version=1');db.commit()
            h=HistoryStore(root)
            try:
                self.assertEqual(h.snapshot(sid)['source_name'],'old.mp4')
                self.assertGreaterEqual(h.connection.execute('PRAGMA user_version').fetchone()[0],2)
            finally:h.close()

def load_tests(loader,tests,pattern):
    suite=unittest.TestSuite()
    for name in TraceTests.__dict__:
        if name.startswith('test_'):suite.addTest(TraceTests(name))
    suite.addTests(loader.loadTestsFromTestCase(MigrationTests));return suite
