"""Run a scene or watch with translation using the current playback owner."""
from pathlib import Path
from engine.shared.source_identity import signature

def _validate_options(args):
    if any(key.startswith('react_v') and key!='react_v5' for key in args):
        raise ValueError('Параметры не соответствуют профилю V5.')


class Processing:
    def __init__(self,playback,engine):
        self.playback,self.engine=playback,engine

    def watch_action(self,action,args):
        _validate_options(args)
        with self.playback.lock:
            job=self.playback.job
            if not job or job['view']['id']!=args.get('job') or job['cancelled'].is_set():
                raise ValueError('Сначала откройте видео.')
            if job['view'].get('owner')!=args.get('owner'):raise ValueError('Видео открыто в другой вкладке.')
            if 'source' in args:raise ValueError('Источник определяется открытым просмотром.')
            source=job.get('stream_source')
            identity=None
            if source is None:
                if 'source' not in job:raise ValueError('Дождитесь выбора видео.')
                source=job['source']
                try:unchanged=signature(Path(source))==job['file_signature']
                except OSError:unchanged=False
                if not unchanged:raise ValueError('Исходный файл изменился. Откройте видео заново.')
                identity=list(job['file_signature'])
            elif not source['size']:
                raise ValueError('TorrServer не сообщил размер видео. Дождитесь данных раздачи.')
            player=job.get('player') if job['view']['target']=='mpv' else None
        if action=='watch/start':
            if job.get('watch'):job['watch'].close(restore=True)
            # Never wait for an IPC reply while holding the application's publication lock.
            if player:
                was_paused=bool(player.snapshot().get('pause'))
                player.command(['set_property','pause',True])
                from lab.features.processing.mpv_status import PlayerStatus
                opening=PlayerStatus(player)
                opening.send(dict(active=True,phase='opening',mode='mix',waiting=True))
            optional={key:args[key] for key in ('subtitles','react_v5') if key in args}
            try:
                if job['cancelled'].is_set():raise ValueError('Просмотр изменился.')
                result=self.engine.watch(source,args.get('playback',{}),job['view']['id'],identity,
                                         recording=args.get('recording'),profile=args.get('profile'),**optional)
                if job['cancelled'].is_set():
                    self.engine.cancel(job['view']['id'])
                    raise ValueError('Просмотр изменился.')
            except Exception:
                if player and not job['cancelled'].is_set():
                    opening.clear()
                    player.command(['set_property','pause',was_paused])
                raise
            if player:
                from lab.features.processing.mpv import MPVWatch
                from lab.features.processing.continuity import Monitor
                watch=MPVWatch(player,self.engine,job['view']['id'],job['cancelled'],lambda **v:self.playback.publish(job,**v),start_thread=False)
                with self.playback.lock:
                    if self.playback.job is not job or job['cancelled'].is_set():raise ValueError('Просмотр изменился.')
                    watch.monitor=Monitor(getattr(self.engine,'directory',None))
                    job['watch']=watch
                if job.get('stream_source') and job.get('client'):
                    observer=job['client']
                    if job['config'].get('torrserver_mode','external')!='external':
                        observer=self.playback.torrserver.stats_client(observer)
                    watch.monitor.start_torrent(observer,job['hash'])
                watch.thread.start()
            return result
        if action=='watch/mode':
            if not job.get('watch'):raise ValueError('Непрерывная озвучка MPV ещё не запущена.')
            return job['watch'].set_mode(args.get('mode'))
        if self.engine.source_id!=job['view']['id']:raise ValueError('Сеанс просмотра изменился.')
        if player and job.get('watch'):return job['watch'].request(args.get('playback',{}))
        return self.engine.playback(args.get('playback',{}),source_id=job['view']['id'])


    def dispatch(self,action,args):
        _validate_options(args)
        if action == "processing/state":
            return self.engine.state()

        if action == "processing/cancel":
            with self.playback.lock:
                if not self.playback.job or self.playback.job["view"]["id"] != args.get("job") or self.playback.job["view"].get("owner") != args.get("owner"):
                    raise ValueError("Обработка принадлежит другой вкладке.")
                watch=self.playback.job.get("watch")
            if watch:watch.close(restore=True)
            self.engine.cancel(args.get("job"))
            return self.engine.state()

        if action == "processing/process":
            with self.playback.lock:
                if not self.playback.job or self.playback.job["view"]["id"] != args.get("job") or self.playback.job["view"].get("owner") != args.get("owner"):
                    raise ValueError("Просмотр изменился. Откройте нужное видео.")
                return self.engine.process(args.get("stage"),args.get("utterance_id"))

        if action in {'watch/start','watch/playback','watch/mode'}:
            return self.watch_action(action,args)

        if action == "processing/start":
            with self.playback.lock:
                job = self.playback.job
                if not job or job["view"]["id"] != args.get("job") or job["cancelled"].is_set():
                    raise ValueError("Сначала откройте локальное видео.")
                if job["view"].get("target") != "browser" or "source" not in job:
                    raise ValueError("Обработка этого среза доступна для локального видео в браузере.")
                if job["view"].get("owner") != args.get("owner"):
                    raise ValueError("Видео открыто в другой вкладке.")
                try: unchanged=signature(Path(job["source"]))==job["file_signature"]
                except OSError: unchanged=False
                if not unchanged: raise ValueError("Исходный файл изменился. Откройте видео заново.")
                optional={key:args[key] for key in ('subtitles','react_v5') if key in args}
                return self.engine.start(job["source"], args.get("from_s"), args.get("to_s"), job["view"]["id"],expected_signature=list(job["file_signature"]),recording=args.get("recording"),profile=args.get("profile"),**optional)

        raise ValueError("Неизвестная команда.")
