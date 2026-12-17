"""Small, presentation-only snapshot for the MPV overlay."""
from contextlib import suppress

STATUS = 'user-data/kadr-dubbing-status'
TOGGLE = 'user-data/kadr-lab-toggle'


def phase(state, waiting):
    if state.get('state') == 'failed':
        return 'error'
    reason = state.get('waiting_reason')
    if reason == 'source_data':
        return 'source'
    if reason == 'source_context':
        return 'context'
    if state.get('stage') == 'complete':
        return 'complete'
    # Project the existing progress notices onto fixed labels. Never forward raw text.
    message = state.get('message', '').casefold()
    for prefix, name in [('загружа','load'), ('прогрева','load'), ('отделя','separation'),
                         ('распозна','recognition'), ('анализируем исход','speakers'),
                         ('синтез','synthesis'), ('сводим','mix')]:
        if message.startswith(prefix):
            return name
    stage = state.get('stage')
    if stage in ('recognition','translation','synthesis','mix'):
        return stage
    return 'preparing' if waiting else 'streaming'


class PlayerStatus:
    def __init__(self, player):
        self.player = player
        self.previous = None

    def send(self, status):
        if status == self.previous:
            return
        self.previous = status
        # Optional display support cannot prevent playback on older MPV builds.
        with suppress(OSError, ValueError):
            self.player.command(['set_property', STATUS, status], timeout=.25)

    def update(self, state, mode, waiting):
        profile = state.get('profile') or {}
        self.send(dict(active=True, mode=mode, waiting=bool(waiting),
                       phase=phase(state, waiting), generation=state.get('generation',0),
                       react=profile.get('version') if profile.get('id')=='ru-single-voice-react' else None,
                       ready_until_s=state.get('ready_until_s',0),
                       duration_s=state.get('source_duration_s',0)))

    def clear(self):
        self.send(dict(active=False))
