"""Only the context worker owns catalog candidates and the prepared-source store."""
from engine.context.subtitles.catalogs import Catalogs
from engine.context.subtitles.service import SubtitleService


class ContextService:
    def __init__(self, directory, *, allowed=()):
        self.tracks = SubtitleService(directory, Catalogs(allowed=allowed))

    def handle(self, action, body, events):
        if action == 'providers':
            return self.tracks.catalogs.providers()
        if action == 'search':
            return self.tracks.catalogs.search(body)
        if action == 'nearby':
            return self.tracks.nearby(body)
        if action == 'prepare_embedded':
            payload, track = body
            return self.tracks.prepare(payload,embedded=track)
        if action == 'prepare':
            return self.tracks.prepare(body)
        if action == 'bind':
            return self.tracks.bind(*body)
        raise ValueError('Неизвестная операция контекста.')

    def close(self):
        pass
