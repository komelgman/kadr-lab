"""Exercise V5 slot ownership with synthetic speech and no network calls."""
import time
from threading import Event
from unittest.mock import patch

from engine.audio_translation.playback.slots import dispatch
from engine.audio_translation.reasoning.coordinator import UtteranceCoordinator
from engine.audio_translation.reasoning import decisions
from engine.audio_translation.reasoning.adaptive_costs import AdaptiveCosts


def replay(slots_probe, texts):
    cancel = slots_probe == 'cancel'
    waiting, interrupted = Event(), Event()
    contexts = {}

    def remote(payload, timeout, check, replies):
        waiting.set()
        try:
            for _ in range(100):
                check()
                time.sleep(.01)
        except InterruptedError:
            interrupted.set()
            raise
        return 'same'

    class Endpoint:
        model_id = 'fixture'

        def evaluator_chat(self,phase,system,payload,schema,limit,check):
            check()
            return {"answer":"0"}

        def _chat(self, system, data, schema):
            if cancel:
                if not waiting.wait(2):
                    raise AssertionError('No overlapping Reason')
                raise ValueError('failed adjacent translation')
            contexts[data] = system
            return {'translation': 'Готово.'}

    costs = AdaptiveCosts()
    for step in ('reason', 'translate', 'tts', 'reconcile'):
        costs.record(Endpoint.model_id, step, .1)
    driver = UtteranceCoordinator(
        generation=1, translator=Endpoint(), costs=costs, clock=time.monotonic,
        deadline_for=lambda _: time.monotonic()+30, check=lambda: None,
        enabled={'reconcile'} if cancel else {'assemble'},
        job={'react_v5': {'reason_mode': 'decisions' if cancel else 'local'}})
    speakers = ['first', 'second'] if cancel else ['first', None, 'second']
    events = [dict(source_id=str(i), speaker_id=speakers[i], text=text, start_s=i, end_s=i+1)
              for i, text in enumerate(texts)]
    caption = dict(source_id='sub', language='en', text='Wrong.' if cancel else 'We saw land.',
                   start_s=0 if cancel else 1, end_s=1 if cancel else 3)
    scope = (0., float(len(events)))

    def submit(event, defer):
        return driver.submit(event, generation=1, audio_scope=scope, text_scope=scope,
                             subtitles=[caption], defer_start=defer)

    with patch.object(decisions, '_remote', remote):
        try:
            dispatch(events, driver, submit, lambda _: None, lambda _: None, scope, scope)
        except ValueError as error:
            if not cancel or str(error) != 'failed adjacent translation':
                raise
            return dict(result=interrupted.is_set())
    if cancel:
        raise AssertionError('Expected failure')
    context = contexts['We saw land.']
    assert 'A — "Before."' in context
    return dict(result=context.split('Текущую фразу произносит участник ')[1].split('.')[0])
