"""Open a source, own its player/session and revoke it on replacement or stop."""
from collections import deque
import logging,math,os,re,secrets,threading,time,uuid
from pathlib import Path
from lab.features.settings.store import mpv_path
from lab.features.playback.sources import Cancelled,TorrServer,VIDEO_EXTENSIONS,check_cancelled,validate_magnet,safe_magnet
from lab.features.playback.players import MPV
from lab.features.playback.picker import select_video

def preview_layers(path, job):
    """Only bind the two named audio stems of a local sample to its playback."""
    layers = {}
    if path.name.lower() != "preview.mp4":
        return layers
    for stage, name in (("background", "background.flac"), ("speech", "vocals.flac")):
        audio = path.with_name(name)
        try:
            if audio.is_symlink() or not audio.is_file():
                continue
            with audio.open("rb") as stream:
                if stream.read(4) != b"fLaC":
                    continue
                stat = os.fstat(stream.fileno())
        except OSError:
            continue
        key = secrets.token_urlsafe(24)
        job.setdefault("layers", {})[key] = (audio, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns))
        layers[stage] = "/media/" + job["view"]["id"] + "/" + key
    return layers

class PlaybackSession:
    def __init__(self,settings,engine,torrserver=None):
        self.settings,self.engine=settings,engine
        self.torrserver=torrserver
        self.lock=threading.RLock()
        self.picker_lock=threading.Lock()
        self.job=None
        self.events=deque(maxlen=30)

    def state(self):
        with self.lock:
            view = dict(self.job["view"]) if self.job else dict(
                id="", stage="idle", message="Выберите видео для просмотра.", files=[], position=0, duration=0, buffered=0)
            return dict(app="kadr-lab", playback=view, events=list(self.events))


    def publish(self, job, **values):
        with self.lock:
            if self.job is not job or job["cancelled"].is_set():
                return
            previous = job["view"]["stage"]
            job["view"].update(values)
            if values.get("stage", previous) != previous:
                self.event(values.get("message", values["stage"]))


    def event(self, message):
        with self.lock:
            self.events.append(dict(time=time.strftime("%H:%M:%S"), message=message))
        logging.info("%s", message)


    def stop(self, job_id=None):
        with self.lock:
            job = self.job
            if not job or (job_id is not None and job_id != job["view"]["id"]):
                return self.state()
            job["cancelled"].set()
            player = job.get("player")
            job["view"].pop("media_url", None)
            job["view"].pop("layers", None)
            if job["view"]["stage"] != "cancelled":
                job["view"].update(stage="cancelled", message="Просмотр остановлен.")
                self.event("Просмотр остановлен.")
        if job.get("watch"): job["watch"].close()
        if player:
            player.stop()
        self.engine.cancel(job["view"]["id"])
        return self.state()


    def run(self, job, work):
        def task():
            try:
                work()
            except Cancelled:
                pass
            except ValueError as exc:
                self.publish(job, stage="error", message=str(exc))
            except Exception:
                # Avoid leaking input URLs, credentials or local paths into the UI/log.
                logging.error("Playback operation failed (%s).", job["view"]["stage"])
                self.publish(job, stage="error", message="Не удалось выполнить запуск. Повторите попытку.")
        threading.Thread(target=task, daemon=True).start()


    def lost_torrserver(self, client):
        with self.lock:
            job = self.job
            if not job or job.get("client") is not client or job["cancelled"].is_set():
                return
            job_id = job["view"]["id"]
        self.stop(job_id)
        with self.lock:
            if self.job is job:
                job["view"].update(stage="error", message="TorrServer остановлен. Проверьте настройки и повторите запуск.")

    def start(self, kind, source, target="mpv", owner=None, paused_at_s=None, expected_mode=None):
        if target not in ("browser", "mpv"):
            raise ValueError("Выберите браузер или MPV.")
        config = {} if target == "browser" and kind == "local" else self.settings.read()
        if owner is not None and (not isinstance(owner, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", owner)):
            raise ValueError("Неверный идентификатор вкладки.")
        if paused_at_s is not None:
            if target!='mpv' or type(paused_at_s) not in (int,float) or not 0<=paused_at_s<86400:
                raise ValueError('Нужна позиция MPV в секундах в пределах суток.')
            config=dict(config,paused_at_s=float(paused_at_s))
        if target == "mpv":
            config["mpv_path"] = mpv_path(config["mpv_path"])
        if kind == "local":
            if not isinstance(source, str) or not source.strip() or len(source) > 32768:
                raise ValueError("Укажите путь к видеофайлу.")
            path = Path(source.strip().strip('"')).expanduser().resolve()
            if not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
                raise ValueError("Не найден видеофайл. Укажите полный путь к существующему видео.")
            if target == "browser" and path.suffix.lower() not in {".mp4", ".m4v", ".webm"}:
                raise ValueError("Для браузера подготовьте MP4 (H.264/AAC) или WebM. Другие форматы можно открыть в MPV.")
            source = str(path.resolve())
            client = None
        elif kind == "torrent":
            mode = config.get("torrserver_mode", "external")
            if expected_mode is not None and mode != expected_mode:
                raise ValueError("Режим TorrServer изменился. Обновите страницу и проверьте настройки.")
            source = safe_magnet(source) if mode == "safe" else validate_magnet(source)
            client = TorrServer(config) if mode == "external" else None
        else:
            raise ValueError("Неизвестный источник видео.")
        job = dict(config=config, cancelled=threading.Event(), player=None, client=client,
                   view=dict(id=uuid.uuid4().hex, stage="preparing", message="Подготовка запуска…",
                             files=[], name="", position=0, duration=0, buffered=0))
        job["view"].update(target=target, owner=owner, kind=kind)
        if kind == "local":
            job["source"] = source
            info = path.stat()
            job["file_signature"] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        if target == "browser" and kind == "local":
            job["media_key"] = secrets.token_urlsafe(24)
            job["view"]["layers"] = preview_layers(path, job)
            job["view"].update(stage="starting", name=path.name,
                               message="Браузер открывает видео…",
                               media_url="/media/" + job["view"]["id"] + "/" + job["media_key"], owner=owner)
        with self.lock:
            previous = self.job
            if previous:
                previous["cancelled"].set()
                previous["view"].pop("media_url", None)
                previous["view"].update(stage="cancelled", message="Просмотр остановлен.")
            self.job = job
            self.event("Запуск локального видео." if kind == "local" else "Получение файлов раздачи.")
        if previous:
            if previous.get("watch"): previous["watch"].close()
            self.engine.cancel(previous["view"]["id"])
        if previous and previous.get("player"):
            previous["player"].stop()
        if target == "browser" and kind == "local":
            return self.state()
        if kind == "torrent":
            def resolve():
                if mode != "external":
                    self.publish(job, message="Запуск TorrServer и проверка портов…")
                    job["client"] = self.torrserver.client(mode, job["cancelled"])
                self.publish(job, stage="resolving", message="TorrServe получает список файлов…")
                torrent_hash, files = job["client"].resolve(source, job["cancelled"])
                check_cancelled(job["cancelled"])
                with self.lock:
                    job["hash"], job["files"] = torrent_hash, files
                if len(files) == 1:
                    file = files[0]
                    self.launch_torrent(job, file)
                else:
                    self.publish(job, stage="choosing", message="Выберите видео из раздачи.", files=files)
            self.run(job, resolve)
        else:
            self.run(job, lambda: self.launch(job, source, {}, path.name))
        return self.state()


    def launch_torrent(self, job, file):
        # Only the resolver may select the remote URL and credentials.
        client=job['client']
        if job['config'].get('torrserver_mode','external') != 'external':
            self._prepare_stream(job,file)
        check_cancelled(job['cancelled'])
        with self.lock:
            check_cancelled(job['cancelled'])
            if self.job is not job:return
            stream=dict(kind='torrserver',server=client.base,torrent_hash=job['hash'],
                        file_index=file['index'],size=file['size'])
            if 'Authorization' in client.headers:stream['authorization']=client.headers['Authorization']
            job['stream_source']=stream
        self.launch(job,client.stream_url(job['hash'],file['index']),client.headers,file['name'])

    def _prepare_stream(self, job, file):
        client, cancelled = job['client'], job['cancelled']
        done = threading.Event()
        def stats():
            while not done.is_set() and not cancelled.is_set():
                try:
                    info = client.request(dict(action='get', hash=job['hash']))
                except ValueError:
                    return
                if not isinstance(info, dict) or done.is_set():
                    return
                fields = {k:info[k] for k in ('active_peers','download_speed')
                          if type(info.get(k)) in (int,float) and 0 <= info[k] < 2**53}
                self.publish(job, torrent_stats=fields)
                done.wait(.7)
        def progress(count, total):
            self.publish(job, stage='preloading', message='Начальная буферизация видео…',
                         name=file['name'], files=[], received=count, goal=total)
        threading.Thread(target=stats, daemon=True).start()
        try:
            client.prebuffer(job['hash'],file['index'],file['size'],cancelled,progress)
        finally:
            done.set()

    def launch(self, job, source, headers, name):
        check_cancelled(job["cancelled"])
        if job["view"]["target"] == "browser":
            if Path(name).suffix.lower() not in {".mp4", ".m4v", ".webm"}:
                raise ValueError("Браузер поддерживает MP4 (H.264/AAC) и WebM. Выберите подходящий файл или MPV.")
            with self.lock:
                check_cancelled(job["cancelled"])
                job["remote_url"] = source
                job["remote_headers"] = dict(headers)
                job["media_type"] = "video/webm" if Path(name).suffix.lower() == ".webm" else "video/mp4"
                job["media_key"] = secrets.token_urlsafe(24)
                self.publish(job, stage="starting", message="Браузер открывает поток…", name=name, files=[],
                             media_url="/media/" + job["view"]["id"] + "/" + job["media_key"])
            return
        player = MPV(job["config"])
        with self.lock:
            check_cancelled(job["cancelled"])
            job["player"] = player
        self.publish(job, stage="starting", message="Запуск MPV…", name=name, files=[])
        try:
            player.play(source, headers, job["cancelled"], lambda **values: self.publish(job, **values))
        finally:
            if job.get("watch"): job["watch"].close()
            self.engine.cancel(job["view"]["id"])


    def choose(self, job_id, index):
        with self.lock:
            job = self.job
            if not job or job["view"]["id"] != job_id or job["view"]["stage"] != "choosing":
                raise ValueError("Список файлов устарел. Откройте раздачу заново.")
            file = next((f for f in job["files"] if type(index) is int and f["index"] == index), None)
            if file is None:
                raise ValueError("Выберите видео из полученного списка.")
            self.publish(job, stage="starting", message="Открытие выбранного видео…")
        self.run(job, lambda: self.launch_torrent(job,file))
        return self.state()


    def browser_state(self, args):
        if set(args) - {"job", "owner", "stage", "position", "duration", "buffered"}:
            raise ValueError("Неверные параметры состояния видео.")
        values = {}
        for key in ("position", "duration", "buffered"):
            if key in args:
                value = args[key]
                if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    raise ValueError("Неверное время видео.")
                values[key] = value
        if "stage" in args:
            stage = args["stage"]
            labels = dict(starting="Браузер открывает видео…", playing="Воспроизводится исходное видео.",
                          paused="Воспроизведение на паузе.", buffering="Ожидание данных видео…",
                          ended="Просмотр завершён.", error="Браузер не смог воспроизвести видео. Подготовьте MP4 с H.264/AAC или WebM либо откройте файл в MPV.")
            if not isinstance(stage, str) or stage not in labels:
                raise ValueError("Неверное состояние видео.")
            values.update(stage=stage, message=labels[stage])
        with self.lock:
            job = self.job
            if job and job["view"]["id"] == args.get("job") and job["view"].get("target") == "browser":
                if args.get("owner") != job["view"].get("owner"):
                    raise ValueError("Видео открыто в другой вкладке.")
                if job["view"]["stage"] != "error":
                    self.publish(job, **values)
        return self.state()


    def dispatch(self,action,args):
        if action == "state":
            return self.state()

        if action == "source/local/select":
            if not self.picker_lock.acquire(blocking=False):
                raise ValueError("Окно выбора файла уже открыто.")
            try:
                return dict(path=select_video())
            finally:
                self.picker_lock.release()

        if action == "play/start":
            return self.start(args.get("kind"), args.get("source"), target=args.get("target"), owner=args.get("owner"),
                              paused_at_s=args.get("paused_at_s"), expected_mode=args.get("expected_mode"))

        if action == "play/browser":
            return self.start("local", args.get("path"), target="browser", owner=args.get("owner"))

        if action == "play/browser-state":
            return self.browser_state(args)

        if action == "play/local":
            return self.start("local", args.get("path"))

        if action == "play/torrent":
            return self.start("torrent", args.get("magnet"))

        if action == "play/choose":
            return self.choose(args.get("job"), args.get("index"))

        if action == "play/stop":
            return self.stop(args.get("job"))

        raise ValueError("Неизвестная команда.")
