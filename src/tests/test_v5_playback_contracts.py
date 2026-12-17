"""V5 pre-refactor controls. Substitute model calls, keep the real session and PCM path."""
import tempfile
import threading
import unittest
from pathlib import Path

from engine.audio_translation.sessions import SessionStore
from engine.audio_translation.playback.audio import RATE
from tests.test_streaming import until
from tests.support_coordinator import event
from tests.support_playback_integration import Pipeline


class ControlledMedia(Pipeline):
    def __init__(self, events, *, fail=None, hold=None, lines=None, worker=None):
        super().__init__(events)
        self.fail, self.hold = fail, hold
        self.lines = lines or {}
        self.worker = worker
        self.pids = []
        self.entered = threading.Event()
        self.read_next = threading.Event()
        self.visited = []
        self.submitted = []
        self.failed = []
        self.model._chat = self.chat

    def stage(self, name):
        self.visited.append(name)
        fail_this_call = self.fail == name
        if self.hold == name:
            self.hold = None
            if fail_this_call:
                self.fail = None
            self.entered.set()
            # Simulate an operation that cannot be interrupted after a seek.
            if not self.release.wait(8):
                raise TimeoutError(name)
            if self.worker is not None:
                from engine.shared.process import WorkerUnavailable
                try:
                    self.worker.call('crash', job={}, timeout=8)
                except WorkerUnavailable:
                    self.failed.append('worker')
                    raise
        if fail_this_call:
            self.failed.append(name)
            raise ValueError('injected-' + name)

    def recognize(self, job, report, check):
        if job['range']['from_s'] > 0:
            self.read_next.set()
        self.stage('input')
        result = super().recognize(job, report, check)
        if self.lines:
            job['context']['language'] = 'fr'
        return result

    def chat(self, system, data, schema):
        if self.model.trace_kind == 'llm.v5_translation_check':
            self.stage('review')
            return dict(issue='none', text=None)
        if self.model.trace_kind != 'llm.v5_translation':
            raise AssertionError(self.model.trace_kind)
        if self.worker is not None:
            self.pids.append(self.worker.call('pid', job={}, timeout=8))
        self.stage('translate')
        if data=='Two.':self.stage('second')
        return dict(translation=self.lines.get(data, 'Переведено.'))

    def mix(self, job, report, check):
        self.stage('mix')
        return super().mix(job, report, check)

    def prepare_mix(self, job, report, check):
        check()
        for row in job['view']['utterances']:
            if row.get('translation_ru'):
                self.stage('tts')
                self.submitted.append(row['translation_ru'])


class PlaybackFixture(unittest.TestCase):
    def start(self, events=None, source=None, **controls):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / 'fixture.mp4'
        path.write_bytes(b'fixture')
        self.media = ControlledMedia(events or [event('a', 'Hello.', 'A', 3., 4.)], **controls)
        self.store = SessionStore(path.parent / 'sessions', self.media)
        self.addCleanup(self.store.close)
        self.addCleanup(self.media.release.set)
        self.sid = self.store.create(dict(
            client='lab', mode='playback', source=source or dict(kind='file', path=str(path)),
            profile=dict(id='ru-single-voice-react', version='5'),
            react_v5=dict(assemble=False, reconcile=False),

            playback=dict(position_s=0., rate=1., paused=False)))['session_id']

    def snapshot(self):
        return self.store.snapshot(self.sid)

    def completed(self):
        def done():
            view = self.snapshot()
            if (view['state'] == 'failed' or view.get('stage') == 'complete'
                    or (view.get('error') or {}).get('retry_allowed')):
                return view
        return until(done, 10.)

    def assert_complete(self, view):
        self.assertEqual(view.get('stage'), 'complete', view.get('message'))
        self.assertEqual(view['ready_until_s'], 20.)
        self.assertEqual(self.store.jobs[self.sid]['audio'].ready_frames,
                         round((20. - view['audio_start_s']) * RATE))


class PlaybackControls(PlaybackFixture):
    def test_language_694_keeps_first_speech_language_across_blocks_and_seek(self):
        from unittest.mock import patch
        recognize = ControlledMedia.recognize
        def bilingual(media, job, report, check):
            result = recognize(media, job, report, check)
            job['context']['language'] = 'ko' if job['range']['from_s'] == 0 else 'en'
            return result
        with patch.object(ControlledMedia, 'recognize', bilingual):
            self.start([event('a','First.', 'A',3.,4.),event('b','Second.', 'B',12.,13.)])
            view = self.completed()
            self.assert_complete(view)
            self.assertEqual([r['react_v5']['language'] for r in view['utterances']], ['ko','ko'])
            self.store.playback(self.sid,dict(command_seq=1,action='seek',position_s=10.))
            view = self.completed()
            self.assert_complete(view)
            self.assertEqual([r['react_v5']['language'] for r in view['utterances']], ['ko'])

    def test_language_694_silence_unknown_and_different_track(self):
        from evals.suites.v5_stream import cases, invoke
        case = next(c for c in cases() if c.id.endswith('.language_694'))
        self.assertEqual(invoke(case.input,case.conditions,None)['result'],case.expected[0].value)

    def test_decision_synthesis_and_publication_follow_different_heartbeats(self):
        from engine.audio_translation.history.store import archive_view
        from unittest.mock import patch
        mixing, resume = threading.Event(), threading.Event()
        original = ControlledMedia.mix

        def delayed_mix(media, job, report, check):
            if job['view']['utterances']:
                mixing.set()
                if not resume.wait(8):
                    raise TimeoutError('mix')
            return original(media, job, report, check)

        prepare = ControlledMedia.prepare_mix

        def timed_prepare(media, job, report, check):
            prepare(media, job, report, check)
            job.update(_media_wait_s=8.64, _media_execution_s=.5)

        with patch.object(ControlledMedia, 'mix', delayed_mix), patch.object(ControlledMedia, 'prepare_mix', timed_prepare):
            self.start(hold='tts')
            self.addCleanup(resume.set)
            self.assertTrue(self.media.entered.wait(5))
            self.store.playback(self.sid, dict(command_seq=1, position_s=1., paused=True))
            self.media.release.set()
            self.assertTrue(mixing.wait(5))
            self.store.playback(self.sid, dict(command_seq=2, position_s=2., paused=True))
            resume.set()
            view = self.completed()
        self.assert_complete(view)
        for data in (view, archive_view(view, False)):
            row = data['utterances'][0]
            self.assertEqual([row.get(k) for k in ('decision_position_s', 'synthesis_ready_position_s',
                                                   'published_position_s')], [0., 1., 2.])

            self.assertEqual(row.get('synthesis_batch'), dict(media_wait_s=8.64, execution_s=.5, lines=1))

    def test_v5_reads_past_two_minutes_without_player_progress(self):
        from unittest.mock import patch
        description=dict(duration=132.,track=dict(index=0),tracks=[dict(index=0)])
        with patch.object(ControlledMedia,'describe',return_value=description):
            self.start()
            result=self.completed()
        self.assertEqual(result['playback']['position_s'],0.)
        self.assertEqual(result['ready_until_s'],132.)
        self.assertIn((116.,128.),self.media.recognized)
        self.assertEqual(result['scheduling']['pending'],0)

    def test_arc01_ready_prefix_and_analysis_continue_during_translation(self):
        self.start(hold='translate')
        self.assertTrue(self.media.entered.wait(5))
        self.assertTrue(self.media.read_next.wait(2))
        until(lambda: self.snapshot()['ready_until_s'] == 3., 2.)
        self.assertFalse(self.media.submitted)
        self.assertEqual(self.store.jobs[self.sid]['audio'].ready_frames, 3 * RATE)
        self.media.release.set()
        self.assert_complete(self.completed())
        self.assertEqual(self.media.submitted, ['Переведено.'])

    def test_arc01_first_voice_ready_while_second_in_same_block_is_pending(self):
        self.start([event('a', 'One.', 'A', 0., 1.), event('b', 'Two.', 'B', 3., 4.)],
                   hold='second', lines={'One.':'Один.', 'Two.':'Два.'})
        self.assertTrue(self.media.entered.wait(5))
        until(lambda:self.snapshot()['ready_until_s']==3., 1.)
        self.assertEqual(self.media.submitted,['Один.'])
        self.media.release.set()
        self.assert_complete(self.completed())
        self.assertEqual(self.media.submitted,['Один.','Два.'])

    def test_arc01_slow_mix_does_not_block_following_translation(self):
        self.start([event('a', 'First.', 'A', 0., 1.), event('b', 'Next.', 'B', 10., 11.)],
                   hold='mix')
        self.assertTrue(self.media.entered.wait(5))
        until(lambda: self.media.visited.count('translate') == 2, 2.)
        self.assertEqual(self.snapshot()['ready_until_s'], 0.)
        self.media.release.set()
        self.assert_complete(self.completed())

    def test_arc09_full_queue_holds_back_expensive_analysis_until_consumed(self):
        from engine.audio_translation.playback.lanes import Lanes
        lanes = Lanes(lambda: None)
        self.addCleanup(lanes.close)
        second = threading.Event()
        def produce():
            yield 1
            second.set()
            yield 2
        lanes.start(produce)
        until(lambda: lanes.analysis.qsize() == 1, 1.)
        self.assertFalse(second.wait(.15))
        self.assertEqual(list(lanes.results(None)), [1, 2])
        lanes.finish()

    def test_arc02_stream_waits_for_available_pcm_and_explicit_end(self):
        from engine.media.pcm import PCMSource
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / ('a'*32 + '.f32le')
        path.write_bytes(b'')
        source = dict(kind='pcm_stream', path=str(path), start_s=0., end_s=9., audio_stream_index=1)
        self.start(source=source)
        until(lambda: self.snapshot().get('waiting_reason') == 'source_data', 3.)
        self.assertFalse(self.media.recognized)
        self.assertIsInstance(self.store.jobs[self.sid]['source'], PCMSource)
        with path.open('ab') as output:
            output.write(bytes(8 * RATE * 8))
        until(lambda: self.snapshot()['ready_until_s'] == 8., 3.)
        self.assertEqual(self.media.recognized, [(0., 8.)])
        with self.assertRaises(ValueError):
            self.store.jobs[self.sid]['source'].read(7., 9.)
        with path.open('ab') as output:
            output.write(bytes(RATE * 8))
        self.assertNotEqual(self.snapshot().get('stage'), 'complete')
        path.with_suffix('.done').touch()
        view = self.completed()
        self.assertEqual(view.get('stage'), 'complete', view.get('message'))
        self.assertEqual(view['ready_until_s'], 9.)
        self.assertEqual(self.media.recognized, [(0., 8.), (8., 9.)])

    def test_arc02_short_extension_and_long_unbroken_speech(self):
        from engine.media.recognition.speech_boundary import word_cut, stream_end
        from types import SimpleNamespace as NS
        self.assertEqual(stream_end(0.,8.,8.5,40.,8.,RATE),8.5)
        self.assertEqual(stream_end(0.,27.5,40.,40.,8.,RATE),28.)
        segments=[NS(words=[NS(start=22.,end=24.),NS(start=24.,end=27.)])]
        self.assertEqual(word_cut(segments,28.),24.)
        self.assertIsNone(word_cut([],28.))

    def test_arc02_speech_continues_across_reads(self):
        from engine.media.recognition.speech_boundary import stable_cut
        self.assertIsNone(stable_cut(8., [(0., 8.)]))
        self.assertAlmostEqual(stable_cut(10., [(0., 8.6), (9.2, 10.)]), 8.9)
        self.assertEqual(stable_cut(10., [(0., 9.1)]), 10.)

    def test_arc03_duplicate_delivery_is_committed_only_once(self):
        from engine.audio_translation.playback.publication import publish
        from unittest.mock import patch
        calls=[]
        def repeat(continuous,job,generation,part,result,check):
            first=publish(continuous,job,generation,part,result,check)
            second=publish(continuous,job,generation,part,result,check)
            calls.append((part['operation_id'],first,second))
            return second
        with patch('engine.audio_translation.playback.stream.publish',repeat):
            self.start()
            view=self.completed()
            self.assert_complete(view)
            self.assertEqual(len(view['utterances']),1)
            self.assertEqual(len(calls),len({k for k,_,_ in calls}))
            self.assertTrue(calls and all(a==b for _,a,b in calls))
            self.assertEqual(self.media.submitted,['Переведено.'])

    def test_arc04_input_wait_does_not_finish_or_fail(self):
        self.start(hold='input')
        self.assertTrue(self.media.entered.wait(5))
        view = self.snapshot()
        self.assertEqual(view['ready_until_s'], 0.)
        self.assertNotIn(view['state'], ('failed', 'cancelled'))
        self.assertNotEqual(view.get('stage'), 'complete')
        self.media.release.set()
        self.assert_complete(self.completed())
        self.assertEqual(self.media.submitted, ['Переведено.'])

    def test_arc04_evaluator_replaces_old_review_before_delivery(self):
        self.start([event('a', 'Room 22.', 'A', 4., 5.)], fail='review')
        state = self.completed()
        self.assert_complete(state)
        self.assertNotIn('review', self.media.visited)
        review=state['utterances'][0]['translation_check']
        self.assertEqual(review['method'],'evaluator_optimizer')
        self.assertIn(review['status'],('accepted','not_reviewed'))
        self.assertEqual(self.media.submitted, ['Переведено.'])

    def test_arc04_mandatory_failures_are_visible_and_no_pcm_bridges_gap(self):
        for stage in ('translate', 'tts'):
            with self.subTest(stage=stage):
                # No safe prefix before this failure. The nonempty prefix has its own ARC-01 check.
                self.start([event('a', 'Hello.', 'A', 0., 1.)], fail=stage)
                state = self.completed()
                self.assertIn(stage, self.media.visited)
                error = state.get('error') or {}
                self.assertTrue(state['state'] == 'failed' or error.get('retry_allowed'))
                self.assertIn('injected-' + stage, error.get('message') or state['message'])
                self.assertEqual(state['ready_until_s'], 0.)
                self.assertEqual(self.store.jobs[self.sid]['audio'].ready_frames, 0)
                self.assertFalse(self.media.submitted)
                self.doCleanups()

    def test_arc05_seek_during_late_tts_error_cannot_fail_new_generation(self):
        self.start([event('a', 'Old.', 'A', 3., 4.), event('b', 'New.', 'B', 13., 14.)],
                   hold='tts', fail='tts', lines={'Old.': 'Старое.', 'New.': 'Новое.'})
        self.assertTrue(self.media.entered.wait(5))
        old = self.snapshot()['generation']
        folder=self.store.jobs[self.sid]['generation_directory']
        driver=self.store.jobs[self.sid]['_drivers'][-1]
        self.store.playback(self.sid, dict(command_seq=1, action='seek', position_s=10.))
        driver.join(2)
        self.assertTrue(folder.exists())
        self.media.release.set()
        view = self.completed()
        self.assert_complete(view)
        until(lambda:not folder.exists(),2.)
        self.assertEqual(self.media.failed, ['tts'])
        self.assertEqual(view['generation'], old + 1)
        self.assertEqual(self.media.submitted, ['Новое.'])

    def test_arc05_seek_rejects_late_translation_and_keeps_user_pause(self):
        self.start([event('a', 'Old.', 'A', 3., 4.), event('b', 'New.', 'B', 13., 14.)],
                   hold='translate', lines={'Old.': 'Старое.', 'New.': 'Новое.'})
        self.assertTrue(self.media.entered.wait(5))
        old = self.snapshot()['generation']
        self.store.playback(self.sid, dict(command_seq=1, action='seek', position_s=10., paused=True))
        self.media.release.set()
        view = self.completed()
        self.assert_complete(view)
        self.assertEqual(view['generation'], old + 1)
        self.assertTrue(view['playback']['paused'])
        self.assertEqual(view['playback']['position_s'], 10.)
        self.assertEqual([r['original_text'] for r in view['utterances']], ['New.'])
        self.assertEqual(self.media.submitted, ['Новое.'])

    def test_arc05_worker_dies_after_seek_new_generation_reopens_it(self):
        from engine.shared.process import Worker
        from tests.test_process_boundaries import CrashFixture
        worker = Worker('arc05', CrashFixture)
        self.addCleanup(worker.close)
        self.start([event('a', 'Old.', 'A', 3., 4.), event('b', 'New.', 'B', 13., 14.)],
                   hold='translate', worker=worker, lines={'Old.': 'Старое.', 'New.': 'Новое.'})
        self.assertTrue(self.media.entered.wait(10), self.snapshot().get('message'))
        self.store.playback(self.sid, dict(command_seq=1, action='seek', position_s=10.))
        self.media.release.set()
        self.assert_complete(self.completed())
        self.assertEqual(self.media.failed, ['worker'])
        self.assertEqual(len(set(self.media.pids)), 2)
        self.assertEqual(self.media.submitted, ['Новое.'])

    def test_fr_mixed_01_group_name_reaches_synthesis_and_publication_once(self):
        # ENG-15. This controls routing only. Check pronunciation separately by listening.
        lines = {'Je sais pas.': 'Не знаю.', 'Kool and the Gang': 'Кул энд зе Гэнг',
                 "C'est bon ?": 'Подойдёт?'}
        events = [event(str(i), text, 'A', 1. + i * 2, 2. + i * 2)
                  for i, text in enumerate(lines)]
        self.start(events, lines=lines)
        view = self.completed()
        self.assert_complete(view)
        self.assertEqual(self.media.submitted, list(lines.values()))
        self.assertEqual([(r['translation_ru'], r['status']) for r in view['utterances']],
                         [(text, 'mixed') for text in lines.values()])
