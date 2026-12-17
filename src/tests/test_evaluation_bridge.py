"""Evaluation stays in lab; engine receives only selectors, never gold."""
import copy,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from lab.application import Application
import test_evaluation as fixtures

class EvaluationBridgeTests(unittest.TestCase):
    def test_same_reference_with_changed_control_masks_is_not_comparable(self):
        from lab.features.evaluation.service import evaluate
        root=Path(self.enterContext(tempfile.TemporaryDirectory()));release=fixtures.ReleaseFixture(root/'gold');app=Application(root/'lab')
        exp=dict(experiment_id='a'*32,conditions_sha256='c'*64,conditions=dict(source=dict(sha256=fixtures.digest(release.original),audio_stream_index=1),
            range=dict(from_s=0,to_s=14),experiment=dict(lookahead_s=10)),execution=dict(session_id='s1'))
        session=dict(session_id='s1',stage='complete',range=dict(from_s=0,to_s=14),audio_stream_index=1,utterances=[])
        first=app.evaluation.store().save(evaluate(exp,session,str(root/'gold'),'clip'))
        release.skips['control']=False;release.publish()
        second=app.evaluation.store().save(evaluate(exp,session,str(root/'gold'),'clip'))
        self.assertEqual(first['reference']['sha256'],second['reference']['sha256'])
        self.assertNotEqual(first['metrics']['asr_hallucination']['denominator'],second['metrics']['asr_hallucination']['denominator'])
        with self.assertRaises(ValueError):app.dispatch('evaluation/compare',dict(before_id=first['report_id'],after_id=second['report_id']))

    def test_changed_release_requires_reselection_and_cannot_be_compared(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()));release=fixtures.ReleaseFixture(root/'gold');app=Application(root/'lab')
        exp=dict(experiment_id='a'*32,conditions_sha256='c'*64,conditions=dict(source=dict(sha256=fixtures.digest(release.original),audio_stream_index=1),
            range=dict(from_s=0,to_s=14),experiment=dict(lookahead_s=10)),execution=dict(session_id='s1'))
        session=dict(session_id='s1',stage='complete',range=dict(from_s=0,to_s=14),audio_stream_index=1,utterances=[])
        app.engine=SimpleNamespace(experiment_get=lambda _:copy.deepcopy(exp),history_session=lambda _:copy.deepcopy(session))
        selection=app.dispatch('evaluation/scenes',dict(root=str(root/'gold')))
        first=app.dispatch('evaluation/run',dict(experiment_id=exp['experiment_id'],root=str(root/'gold'),clip_id='clip',manifest_sha256=selection.get('manifest_sha256')))
        release.skips['control']=False;release.publish()
        with self.assertRaisesRegex(ValueError,'выпуск|манифест|набор'):
            app.dispatch('evaluation/run',dict(experiment_id=exp['experiment_id'],root=str(root/'gold'),clip_id='clip',manifest_sha256=selection.get('manifest_sha256')))
        fresh=app.dispatch('evaluation/scenes',dict(root=str(root/'gold')))
        second=app.dispatch('evaluation/run',dict(experiment_id=exp['experiment_id'],root=str(root/'gold'),clip_id='clip',manifest_sha256=fresh.get('manifest_sha256')))
        with self.assertRaises(ValueError):app.dispatch('evaluation/compare',dict(before_id=first['report_id'],after_id=second['report_id']))

    def test_lab_evaluates_stores_reads_and_compares_without_sending_gold(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()));release=fixtures.ReleaseFixture(root/'gold')
        app=Application(root/'lab');calls=[]
        source=dict(sha256=fixtures.digest(release.original),audio_stream_index=1)
        exp=dict(experiment_id='a'*32,conditions_sha256='c'*64,conditions=dict(source=source,range=dict(from_s=0,to_s=14),experiment=dict(lookahead_s=10)),execution=dict(session_id='s1'))
        session=dict(session_id='s1',stage='complete',range=dict(from_s=0,to_s=14),audio_stream_index=1,utterances=[fixtures.output('u1',1,2),fixtures.output('u2',3,4,'q','male','p','female')])
        def get_exp(identifier):calls.append(('get',identifier));return copy.deepcopy(exp)
        def get_session(identifier):calls.append(('session',identifier));return copy.deepcopy(session)
        app.engine=SimpleNamespace(experiment_get=get_exp,history_session=get_session)
        selected=app.dispatch('evaluation/scenes',dict(root=str(root/'gold')))
        self.assertEqual(selected['scenes'][0]['clip_id'],'clip')
        first=app.dispatch('evaluation/run',dict(experiment_id=exp['experiment_id'],root=str(root/'gold'),clip_id='clip',manifest_sha256=selected['manifest_sha256']))
        session['utterances'][0]['grammatical_gender']='male'
        second=app.dispatch('evaluation/run',dict(experiment_id=exp['experiment_id'],root=str(root/'gold'),clip_id='clip',manifest_sha256=selected['manifest_sha256']))
        result=app.dispatch('evaluation/compare',dict(before_id=first['report_id'],after_id=second['report_id']))
        self.assertLess(result['metrics']['speaker_gender']['value_delta'],0)
        app.engine=None
        self.assertEqual(app.dispatch('evaluation/get',dict(report_id=first['report_id'])),first)
        self.assertEqual(len(app.dispatch('evaluation/list',{})['items']),2)
        self.assertTrue(all(len(item)==2 and not str(root/'gold') in item for item in calls))

if __name__=='__main__':unittest.main()
