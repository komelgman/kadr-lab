import unittest
from unittest.mock import patch
from tests.support_coordinator import setup, event


class PlayoutTests(unittest.TestCase):
    def test_completed_speech_does_not_wait_for_observations(self):
        driver,model,clock=setup()
        driver.job={'react_v5':{}}
        driver.enabled={'assemble','reconcile'}
        for n,text in enumerate(('I am ready.','Yes.')):
            out=driver.submit(event(str(n),text,str(n),n,n+1),generation=1,audio_scope=(0.,2.))
            self.assertEqual(out['pending'],0)
            self.assertEqual(len(out['ready']),1)
        self.assertEqual([x['data'] for x in model.calls],['I am ready.','Yes.'])

    def test_analyzed_silence_closes_wait_when_next_voice_would_start_new_scene(self):
        driver,model,clock=setup()
        driver.job={'react_v5':dict(reason_mode='local')}
        driver.enabled={'assemble'}
        driver.costs.record(model.model_id,'reconcile',.2)
        model._chat=lambda system,data,schema:dict(answer='1')
        driver.submit(event('one','After the','A',0.,1.),generation=1,audio_scope=(0.,1.))
        self.assertEqual(len(driver.entries),1)
        model._chat=type(model)._chat.__get__(model)
        value=driver.end_batch(generation=1,audio_scope=(0.,12.),text_scope=None,pressure=False)
        self.assertEqual(value['pending'],0)
        self.assertIn('dialogue_gap',[step.get('reason') for step in value['ready'][0]['events']])

    def test_speed_change_and_delivery_update_the_same_tasks(self):
        from types import SimpleNamespace
        import threading
        from engine.audio_translation.playback.deadline import PlaybackClock
        from engine.audio_translation.playback.playout_budget import PlayoutBudget,Work
        from engine.audio_translation.playback.queue import Deadlines
        driver,model,now=setup()
        clock=PlaybackClock(dict(position_s=10.,rate=1.,paused=False),0.)
        budget=PlayoutBudget(threading.RLock(),driver.costs,model.model_id,Deadlines(0.,0.),
                             dict(playback_clock=clock),dict(ready_until_s=30.),now)
        cycle=SimpleNamespace(data=dict(target=dict(start_s=32.)),trace_id='a',translation=None,job={})
        budget.recognized({'a':Work(32.),'b':Work(33.)},final=True)
        budget.refresh(cycle)
        self.assertEqual(cycle.job['_optional_until'],20.)
        now.now=2.
        clock.update(dict(rate=2.),now())
        budget.refresh(cycle)
        self.assertEqual(cycle.deadline,12.)
        self.assertEqual(cycle.job['_optional_until'],10.5)
        budget.translated(['a','b'])
        self.assertEqual(budget.tasks,{'a':Work(32.,True)})
        budget.prepared(['a','b'])
        budget.published()
        self.assertFalse(budget.tasks)
        self.assertEqual(budget.in_delivery,0)

    def test_budget_archive_includes_denials_and_rechecks(self):
        from evals.suites.playout_control import replay
        from engine.audio_translation.history.store import archive_reasoning
        sample = replay(16., 8.64, 0, choice_time=16.)
        steps = archive_reasoning(dict(steps=sample['steps']))['steps']
        admission, retry = [s for s in steps if s['action']=='admission'][:2]
        self.assertEqual(admission['allowed'], ['reconcile','translate'])
        self.assertEqual(admission['budget']['pending'], 2)
        self.assertAlmostEqual(admission['budget']['due_s'], 17.44)
        self.assertEqual(admission['budget']['lead_s'], 16.)
        self.assertAlmostEqual(admission['budget']['delivery_s'], .1)
        price = admission['tools']['reconcile']
        self.assertEqual((price['reserve_s'], price['reason_s'], price['tool_s']), (.9, .2, .4))
        self.assertTrue(retry['recheck'])
        self.assertEqual(retry['tools']['reconcile']['reason'], 'no_ready_audio')
        self.assertEqual(sample['result'][1], ['reason','translate'])
        self.assertEqual(replay(16., 0., 0, calibrated=False)['result'][:2], ['unknown_cost',['translate']])

    def test_lock_contention_is_not_synthesis(self):
        from engine.media.client import MediaClient
        from unittest.mock import MagicMock
        client=MediaClient.__new__(MediaClient)
        clock=[0.]
        client._call_lock=MagicMock()
        client._call_lock.__enter__.side_effect=lambda:clock.__setitem__(0,8.64)
        client._run=lambda *a:clock.__setitem__(0,9.14)
        job={'react_v5':{}}
        with patch('time.monotonic',side_effect=lambda:clock[0]):
            client.run('prepare_mix',job,None,lambda:None)
        self.assertAlmostEqual(job.get('_media_execution_s',clock[0]),.5)
        self.assertAlmostEqual(job['_media_wait_s'],8.64)
