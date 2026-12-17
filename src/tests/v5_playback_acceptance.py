"""Explicit target checks. Run with python -m unittest tests.v5_playback_acceptance."""
from tests.test_v5_playback_contracts import PlaybackFixture, event


class TargetPlayback(PlaybackFixture):
    def test_arc01_analysis_advances_while_translation_is_held(self):
        self.start([event('a', 'A.', 'A', 3., 4.), event('b', 'B.', 'B', 12., 13.)],
                   hold='translate')
        self.assertTrue(self.media.entered.wait(5))
        try:
            self.assertTrue(self.media.read_next.wait(2),
                            'ARC-01: no second recognition while first translation is pending')
        finally:
            self.media.release.set()
        self.assert_complete(self.completed())

    def check_recovery(self, stage, paused):
        # A completed interval, a persistent outage, then a manual retry after repair.
        self.start([event('b', 'Room.', 'B', 10., 11.)], fail=stage)
        state = self.completed()
        self.assertIn(stage, self.media.failed)
        self.assertGreater(state['ready_until_s'], 0.)
        self.assertLessEqual(state['ready_until_s'], 10.)
        self.assertFalse(self.media.submitted)
        error = state.get('error') or {}
        self.assertTrue(error.get('retry_allowed'),
                        f"ARC-04 {stage}: {state['state']}, retry metadata missing")
        self.assertIn(state['state'], ('preparing', 'active'))
        self.assertTrue(error['message'] and error['code'] and error['operation_id'])
        self.assertEqual(error['stage'], 'translation' if stage == 'translate' else 'synthesis')
        self.assertGreaterEqual(error['attempt'], 1)
        generation = state['generation']
        self.store.playback(self.sid, dict(command_seq=1, position_s=2., paused=paused))
        self.media.fail = None
        command = dict(command_seq=2, action='retry', generation=generation,
                       operation_id=error['operation_id'], attempt=error['attempt'])
        accepted = self.store.playback(self.sid, command)
        self.assertEqual(self.store.playback(self.sid, command), accepted)
        view = self.completed()
        self.assert_complete(view)
        self.assertEqual(view['generation'], generation)
        self.assertEqual(view['playback']['position_s'], 2.)
        self.assertEqual(view['playback']['paused'], paused)
        self.assertFalse(view.get('error'))
        self.assertEqual(self.media.submitted, ['Переведено.'])
        self.assertEqual(len(view['utterances']), 1)
        if stage == 'tts':
            self.assertEqual(self.media.visited.count('translate'), 1)

    def test_arc04_retry_translation(self):
        self.check_recovery('translate', paused=False)

    def test_arc04_retry_tts_while_paused(self):
        self.check_recovery('tts', paused=True)
