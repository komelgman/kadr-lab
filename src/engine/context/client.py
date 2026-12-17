"""Prepare and bind immutable tracks once. Playback reads local, scope-filtered snapshots."""
from engine.shared.process import Worker, WorkerUnavailable
from engine.shared.errors import SubtitleError


def create_service(directory, allowed):
    from engine.context.service import ContextService
    return ContextService(directory, allowed=allowed)


class ContextClient:
    def __init__(self, directory, media=None, *, allowed=()):
        from engine.shared.catalog_policy import catalog_ids
        self.allowed = tuple(catalog_ids(allowed))
        self.media = media
        self.worker = Worker('kadr-context', create_service, directory=directory, allowed=self.allowed)
        self.catalogs = self

    def _call(self, action, payload=None):
        try:
            return self.worker.call(action, payload)
        except WorkerUnavailable as error:
            raise SubtitleError('Сервис контекста недоступен.', 503, 'context_unavailable') from error

    def providers(self):
        return self._call('providers')

    def search(self, payload):
        return self._call('search', payload)

    def nearby(self, payload):
        result = self._call('nearby', payload)
        if self.media is not None:
            from engine.context.subtitles.service import embedded_item
            try:
                tracks = self.media.tracks(payload['video_path'])
                result['items'].extend(embedded_item(t) for t in tracks)
            except (ValueError,WorkerUnavailable):
                # A damaged or unsupported container must not hide matching files.
                result['embedded_unavailable'] = True
        return result

    def prepare(self, payload):
        from engine.context.subtitles.service import command
        from engine.context.subtitles.contracts import PrepareSubtitle
        from engine.context.subtitles.text import MAX_BYTES
        request = command(PrepareSubtitle,payload)
        if request.source.kind=='embedded':
            if self.media is None:
                raise ValueError('Чтение дорожек недоступно.')
            try:
                track = self.media.extract_track(request.video_path,request.source.stream_index,MAX_BYTES)
            except WorkerUnavailable as error:
                raise SubtitleError('Сервис медиа недоступен.',503,'media_unavailable') from error
            return self._call('prepare_embedded', (payload,track))
        return self._call('prepare', payload)

    def bind(self, selection, video):
        return self._call('bind', (selection, video))

    def close(self):
        self.worker.close()
