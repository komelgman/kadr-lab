"""Deterministic control for the media wait and the next V5 admission."""
from types import SimpleNamespace
from threading import RLock
from unittest.mock import MagicMock, patch


def replay(opera_lead, wait, slow, *, context=None, choice_time=.2, calibrated=True, reset_edit=False):
    from engine.audio_translation.playback.deadline import PlaybackClock
    from engine.audio_translation.playback.playout_budget import PlayoutBudget, Work
    from engine.audio_translation.playback.queue import Deadlines
    from engine.audio_translation.reasoning.adaptive_costs import AdaptiveCosts
    from engine.audio_translation.reasoning.cycle import UtteranceCycle
    from engine.media.client import MediaClient

    tick = [0.]
    def now():
        return tick[0]

    job = dict(react_v5=dict(reason_mode='local'))
    client = MediaClient.__new__(MediaClient)
    client._call_lock = MagicMock()
    client._call_lock.__enter__.side_effect = lambda: tick.__setitem__(0, wait)
    client._run = lambda *args: tick.__setitem__(0, wait + .5)
    with patch('time.monotonic', now):
        client.run('prepare_mix', job, None, lambda: None)

    costs = AdaptiveCosts(playout=True)
    for name, seconds in [('tts', job['_media_execution_s']), ('reason', .2),
                          ('reconcile', .4), ('mix', .1)]:
        if calibrated or name!='reconcile':
            costs.record('control', name, seconds)
    for seconds in [.4]*12 + [17.44]*slow:
        costs.record('control', 'translate', seconds)
    # Match the remaining lead across the two runs, after the preceding TTS.
    playback = dict(position_s=5., rate=1., paused=False)
    job['playback_clock'] = PlaybackClock(playback, now())
    view = dict(playback=playback, ready_until_s=5. + opera_lead)
    ledger = PlayoutBudget(RLock(), costs, 'control', Deadlines(0., 0.), job, view, now)
    uid = context['target']['source_id'] if context else 'a'
    ledger.recognized({uid: Work(22.44), 'b': Work(24.)}, final=True)
    calls = []
    def chat(system, data, schema):
        if 'answer' in schema['properties']:
            calls.append('reason')
            tick[0] += choice_time
            return dict(answer='1')
        if 'action' in schema['properties']:
            calls.append('reconcile')
            tick[0] += .4
            if reset_edit:
                raise ConnectionResetError()
            return dict(action='keep',original='',replacement='')
        calls.append('translate')
        if reset_edit:
            calls.append(data)
        tick[0] += .4
        return dict(translation='Ты здесь?')

    if context is None:
        context = dict(language='fr', subtitles=[dict(source_id='sub-fr:0',language='fr',text='Tu es ici ?',start_s=22.44,end_s=22.72)], facts={},
            target=dict(id=12, source_id='a', source_ids=['a'], text='Tu es là ?', speaker_id='A',
                    start_s=22.44, end_s=22.72),
            observations=[dict(source_id='prev', text='Oui.', speaker_id='B', start_s=21., end_s=22.)])
    cycle = UtteranceCycle(**context, generation=1, job=job, clock=now, deadline=now()+17.44,
        translator=SimpleNamespace(model_id='control', _chat=chat, evaluator_chat=lambda *args: {'answer':'0'}), costs=costs, check=lambda: None,
        enabled={'reconcile'})
    cycle.budget = ledger
    result = cycle.advance(audio_scope=(0., 24.))
    if reset_edit:
        failures = [s['action'] for s in result['events'] if s['status']=='failed']
        return dict(result=[calls, failures, result['translation']])
    gate = next((s for s in result['events'] if s['action']=='admission'), {})
    why = gate.get('tools', {}).get('reconcile', {}).get('reason')
    return dict(result=[why, calls, costs.estimate('control', 'tts'), job['_media_wait_s']], gate=gate, steps=result['events'])
