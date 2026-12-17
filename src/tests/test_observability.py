"""Hierarchy, retries, privacy and compatibility across actual LangGraph threads."""
import json,sqlite3,tempfile,unittest
from contextlib import closing
from pathlib import Path
from test_history_engine import HistoryEngineTests
from engine.audio_translation.history.store import HistoryStore,HistoryError
from engine.audio_translation.workflows import run_stage
class ObservabilityTests(HistoryEngineTests):
    def test_assembly_records_duration_without_exposing_unpermitted_text(self):
        from engine.audio_translation.reasoning.assembly_flow import AssemblyFlow
        sid=self.created();job=self.store.jobs[sid];job['trace']=self.store.recorder(job)
        flow=AssemblyFlow(generation=job['view']['generation'])
        rows=[dict(source_id='u1',text='PRIVATE-ASSEMBLY-CONTENT',start_s=10.,end_s=11.,speaker_id='speaker-1')]
        flow.feed(job,rows,now=0.,deadline_for=lambda _:10.,reserve_for=lambda _:2.,
                  audio_scope=(0.,20.),text_scope=(0.,20.))
        operations=[r['operation'] for r in self.store.trace(sid,dict(limit=200))['items']
                    if r.get('operation',{}).get('kind')=='tool.utterance_assembly']
        self.assertTrue(operations)
        self.assertEqual(operations[-1]['status'],'succeeded')
        self.assertGreaterEqual(operations[-1]['duration_ms'],0.)
        self.assertNotIn('PRIVATE-ASSEMBLY-CONTENT',json.dumps(operations))

    def test_parent_and_attempt_cross_graph_threads_and_bind_versions(self):
        sid=self.created();job=self.store.jobs[sid];recorder=self.store.recorder(job);job['trace']=recorder
        class Pipeline:
            def translate(self,job,*args):
                for attempt in (1,2):
                    with job['trace'].operation('llm.eo_check','translation',['u1'],node='review',attempt=attempt) as op:
                        op.checks=[dict(name='schema',status='passed',evidence='PRIVATE-EVIDENCE')]
                return dict(utterances=job['view']['utterances'])
        with recorder.operation('stage.translation','translation',['u1']):run_stage(Pipeline(),job,'translation',lambda *a,**k:None,lambda:None)
        recorder.bind()
        records=self.store.trace(sid,dict(utterance_id='u1',limit=200))['items']
        ops={r['operation']['id']:r['operation'] for r in records if 'operation' in r}
        calls=[o for o in ops.values() if o['kind']=='llm.eo_check'];self.assertEqual([o['attempt'] for o in calls],[1,2])
        for op in calls:
            parent=ops[op['parent_id']];self.assertEqual(parent['kind'],'graph.node.translation')
            self.assertEqual(ops[parent['parent_id']]['kind'],'stage.translation')
            self.assertTrue(op['replicas'][0]['revision_id']);self.assertEqual(op['checks'][0]['status'],'passed')
            self.assertNotIn('PRIVATE-EVIDENCE',json.dumps(op))
    def test_manual_synthesis_node_links_only_the_selected_replica(self):
        import copy
        sid=self.created();job=self.store.jobs[sid]
        other=copy.deepcopy(job['view']['utterances'][0]);other.update(utterance_id='u2',start_s=12,end_s=13)
        job['view']['utterances'].append(other);self.store._record(job,'test.second_replica')
        self.store.process(sid,dict(stage='translation'));self.ready(sid)
        self.store.process(sid,dict(stage='synthesis',utterance_id='u1'));self.ready(sid)
        calls=[r['operation'] for r in self.store.trace(sid,dict(utterance_id='u2',limit=200))['items'] if r.get('operation',{}).get('kind')=='graph.node.synthesis']
        self.assertEqual(calls,[])

    def test_incremental_cursor_observes_late_revision_binding(self):
        sid=self.created();job=self.store.jobs[sid];recorder=self.store.recorder(job)
        with recorder.operation('llm.late','translation',['u1']):pass
        page=self.store.trace(sid,dict(limit=200));op=next(r['operation'] for r in page['items'] if r.get('operation',{}).get('kind')=='llm.late')
        self.assertEqual(op['replicas'],[]);self.assertTrue(page['resume_cursor'])
        recorder.bind()
        after=self.store.trace(sid,dict(limit=200,cursor=page['resume_cursor']))
        calls=[r['operation'] for r in after['items'] if r.get('operation',{}).get('id')==op['id']]
        self.assertTrue(calls,'Binding must produce a new cursor-visible operation event')
        self.assertTrue(calls[-1]['replicas'][0]['revision_id'])


    def test_foreign_or_missing_parent_is_rejected_atomically(self):
        sid=self.created();other=self.created()
        parent=self.store.history.details.begin(sid,1,'stage.translation','translation')
        before=self.store.history.connection.execute('SELECT COUNT(*) FROM operations').fetchone()[0]
        for invalid in (parent,'missing'):
            with self.assertRaises(HistoryError):self.store.history.details.begin(other,1,'llm.chat','translation',parent_id=invalid)
        self.assertEqual(before,self.store.history.connection.execute('SELECT COUNT(*) FROM operations').fetchone()[0])
    def test_recorded_checks_keep_evidence_only_with_model_input_permission(self):
        payload=self.payload(True);payload['recording']['save_inputs']=True
        sid=self.store.create(payload)['session_id'];self.ready(sid);job=self.store.jobs[sid];recorder=self.store.recorder(job)
        with recorder.operation('gate.validation','translation',['u1']) as op:op.checks=[dict(name='source_evidence',status='passed',evidence='Exact source quote')]
        recorder.bind();calls=[r['operation'] for r in self.store.trace(sid,dict(limit=200))['items'] if r.get('operation',{}).get('kind')=='gate.validation']
        self.assertEqual(calls[-1]['checks'][0]['evidence'],'Exact source quote')
class MigrationTests(unittest.TestCase):
    def test_schema_three_keeps_session_and_operation_with_unknown_context(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)
            with closing(sqlite3.connect(path/'history.sqlite3')) as db:
                db.executescript((Path(__file__).parent/'history-v3.sql').read_text(encoding='utf-8'))
                profile=dict(profile=dict(id='ru-single-voice',version='1'),recording=dict(save_text=False,save_inputs=False,save_stage_audio=[]))
                db.execute('INSERT INTO profile_snapshots VALUES(?,?,?,?)',('p','hash','0.5',json.dumps(profile)))
                db.execute("INSERT INTO sessions(id,profile_id,instance_id,started_at,client,mode,source_name,state,archive_status,recording_json,latest_generation) VALUES('sid','p','old','2026-01-01','lab','playback','old.mp4','ready','closed','{}',1)")
                db.execute("INSERT INTO sources VALUES('src','sid','file','old.mp4','[]','file_metadata',NULL)")
                db.execute('INSERT INTO generations VALUES(?,?,?,?,?,?,?,?,?,?,?)',('sid',1,'src',None,0,None,'opened','2026-01-01',None,'closed',json.dumps(dict(source_name='old.mp4',utterances=[]))))
                db.execute("INSERT INTO operations VALUES('op','sid',1,1,'llm.chat','translation','2026-01-01',NULL,5,'succeeded',NULL,NULL,'[]',NULL)")
                db.execute("INSERT INTO events VALUES('sid',1,1,'2026-01-01','translation','operation.succeeded','ready',NULL)")
                db.execute("INSERT INTO operation_events VALUES('sid',1,'op')")
                db.commit()
            history=HistoryStore(path)
            try:
                self.assertEqual(history.snapshot('sid')['source_name'],'old.mp4')
                op=history.details.records('sid')['items'][0]['operation']
                self.assertIsNone(op['parent_id']);self.assertIsNone(op['attempt']);self.assertEqual(op['checks'],[])
                self.assertEqual(history.connection.execute('PRAGMA user_version').fetchone()[0],7)
                self.assertEqual(history.connection.execute('PRAGMA foreign_key_check').fetchall(),[])
            finally:history.close()
def load_tests(loader,tests,pattern):
    suite=unittest.TestSuite()
    for name in ObservabilityTests.__dict__:
        if name.startswith('test_'):suite.addTest(ObservabilityTests(name))
    suite.addTests(loader.loadTestsFromTestCase(MigrationTests));return suite
