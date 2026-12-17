"""V5-PLAYOUT-HOLD-1215: buffering must preserve viewing intent."""
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from tests.v5_stream_acceptance import consume, RATE, FRAME_BYTES


class StreamAcceptanceTests(unittest.TestCase):
    def run_stream(self, schedule, duration=6., origin=10.):
        now = 100.
        calls = []

        def advance(seconds):
            nonlocal now
            now += seconds

        class Audio:
            header = b'wav'
            ready_frames = 0
            def read(self, offset, size):
                assert offset + size <= len(self.header) + self.ready_frames * FRAME_BYTES
                return b'x' * size

        audio = Audio()
        class Store:
            jobs = {'s': {'audio': audio, 'view': {'generation': 2}}}
            def snapshot(self, sid):
                ready, speech = schedule(now - 100.)
                audio.ready_frames = round(ready * RATE)
                return dict(state='active', continuous=True, session_id=sid, generation=2,
                            source_duration_s=origin+duration, audio_start_s=origin,
                            ready_until_s=origin+ready, audio_url='/audio/2', audio_stream_index=3,
                            scheduling=dict(policy='react_v5', analyzed_until_s=origin+duration),
                            playback=dict(paused=False, rate=3., position_s=origin),
                            utterances=[dict(start_s=origin, translation_ru='да', synthesis=True)] if speech else [])
            def playback(self, sid, command):
                calls.append((now - 100., command))
                return self.snapshot(sid)

        report = {}
        with patch('time.monotonic', side_effect=lambda: now), patch('time.sleep', side_effect=advance), redirect_stdout(StringIO()):
            seq = consume(Store(), 's', origin, duration, 7, now, 3., report, lambda: None)
        self.assertEqual(seq, 7 + len(calls))
        self.assertEqual([c['command_seq'] for _,c in calls], list(range(8,seq+1)))
        self.assertAlmostEqual(report['played_s'], duration, delta=.5/RATE)
        return report, calls

    def test_automatic_wait_keeps_reporting_stationary_position_and_play_intent(self):
        report, calls = self.run_stream(lambda t: (3. if t<3 else 6., True))
        self.assertEqual(len(report['stalls']), 1)
        self.assertFalse(any(c['paused'] for _,c in calls))
        stalled = [c['position_s'] for t,c in calls if 1.2<t<3.]
        self.assertGreaterEqual(len(stalled), 2)
        self.assertEqual(set(stalled), {report['stalls'][0]['at_s']})
        self.assertTrue(all(c['rate']==3. and 'action' not in c for _,c in calls))

    def test_short_background_prefix_does_not_start_or_stall(self):
        report, _ = self.run_stream(lambda t: (3.,False) if t<2 else (6.,True))
        self.assertGreaterEqual(report['first_pcm_s'], 2.)
        self.assertEqual(report['stalls'], [])
