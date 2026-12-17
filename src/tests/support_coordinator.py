"""Current cycles are scheduled independently for multiple source utterances."""

from tests.support_cycle import Clock, Model



def setup():
    from engine.audio_translation.reasoning.adaptive_costs import AdaptiveCosts
    from engine.audio_translation.reasoning.coordinator import UtteranceCoordinator

    clock = Clock()
    model = Model(clock=clock)
    costs = AdaptiveCosts()
    for action in ("reason", "translate", "tts"):
        costs.record(model.model_id, action, 1.0)
    coordinator = UtteranceCoordinator(
        generation=1,
        translator=model,
        costs=costs,
        clock=clock,
        deadline_for=lambda _: 30.0,
        enabled={"assemble"},
        check=lambda: None,
    )
    return coordinator, model, clock


def event(sid, text, speaker, start, end):
    return dict(source_id=sid, text=text, speaker_id=speaker, start_s=start, end_s=end)
