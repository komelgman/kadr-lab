"""Own one pinned TorrServer process per lab, never adopt an existing listener."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import threading
import time

from engine.shared.ownership import ProcessGroup
from lab.features.playback.sources import Cancelled, TorrServer, check_cancelled
from lab.features.playback.windows_ports import endpoints

SHA256 = 'aaedd084184a25356f2c2b8aaaff411a3106f63919c8ff3203dd4b52a12b3d74'
SAFE = dict(StoreSettingsInJson=True, CacheSize=64*1024*1024, PreloadCache=5,
            ReaderReadAhead=95, ConnectionsLimit=25, TorrentDisconnectTimeout=45,
            EnableIPv6=False, EnableLPD=False, EnableDLNA=False, EnableBonjour=False,
            DisableDHT=True, DisablePEX=True, DisableUTP=True, DisableUPNP=True,
            DisableUpload=True, DisableTCP=False, RetrackersMode=0, ResponsiveMode=True,
            EnableRutorSearch=False, EnableTorznabSearch=False)


def configuration(folder, mode):
    folder = Path(folder)
    args = ['--path', str(folder)]
    port, username, password = 8090, '', ''
    if mode == 'safe':
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        username, password = 'lab', secrets.token_hex(24)
        (folder/'settings.json').write_text(json.dumps({'BitTorr':SAFE}), encoding='utf-8')
        (folder/'accs.db').write_text(json.dumps({username:password}), encoding='utf-8')
        # pubipv4 skips the DNS public-IP probe. It is not a listener address.
        args += ['--ip', '127.0.0.1', '--port', str(port), '--torrentaddr', '127.0.0.1:0',
                 '--httpauth', '--rdb', '--pubipv4', '0.0.0.0']
    elif mode != 'standard':
        raise ValueError("Неизвестный режим TorrServer.")
    else:
        with socket.socket() as reservation:
            reservation.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                reservation.bind(('127.0.0.1', port))
            except OSError:
                raise ValueError("Порт 8090 занят. Выберите свой сервер или освободите порт.") from None
    return args, port, TorrServer(dict(torrserver_url=f'http://127.0.0.1:{port}',
                                       username=username, password=password))


def listening(child, mode, port):
    if child.poll() is not None:
        raise ValueError("TorrServer завершил работу. Проверьте режим и доступность порта.")
    try:
        rows = list(endpoints(child.pid))
    except OSError:
        raise ValueError("Windows не разрешила проверить сетевые порты TorrServer.") from None
    if mode == 'safe' and any(not ip.is_loopback for _, ip, _ in rows):
        raise ValueError("TorrServer остановлен из-за внешней сетевой привязки.")
    return any(proto == 'tcp' and number == port and (ip.is_loopback or ip.is_unspecified)
               for proto, ip, number in rows)


class ManagedTorrServer:
    def __init__(self, settings):
        self.settings = settings
        self.lock = threading.RLock()
        self.starting = threading.Lock()
        self.on_loss = None
        self.process = self.group = self.temp = self.connection = None
        self.mode = None
        self.closed = False

    def _validate(self, mode):
        data = self.settings.read(public=True)
        if self.closed or data['torrserver_mode'] != mode:
            raise ValueError("Режим изменился. Откройте видео заново.")
        if mode == 'standard' and data.get('network_consent') is not True:
            raise ValueError("Подтвердите сетевые риски в настройках TorrServer.")

    def _spawn(self, mode):
        exe = self.settings.torrserver_exe.resolve()
        with exe.open('rb') as handle:
            if hashlib.file_digest(handle, 'sha256').hexdigest() != SHA256:
                raise ValueError("SHA-256 TorrServer не совпал. Повторите установку.")
        self.temp = tempfile.TemporaryDirectory(prefix='kadr-'+mode+'-', ignore_cleanup_errors=True)
        args, self.port, self.connection = configuration(self.temp.name, mode)
        self.group = ProcessGroup(secrets.token_hex(16))
        self.mode = mode
        env = {k:v for k,v in os.environ.items() if k.upper() in
               ('SYSTEMROOT','WINDIR','SYSTEMDRIVE','TEMP','TMP')}
        env['PATH'] = str(Path(os.environ['SYSTEMROOT'])/'System32')
        self.process = subprocess.Popen([str(exe), *args], cwd=self.temp.name, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        if not self.group.api.AssignProcessToJobObject(self.group.handle, int(self.process._handle)):
            raise OSError("Cannot own TorrServer")

    def client(self, mode, cancelled):
        # Serialize launches, but never block a revocation on a network round trip.
        with self.starting:
            launching = False
            try:
                with self.lock:
                    self._validate(mode)
                    check_cancelled(cancelled)
                    if self.process and self.process.poll() is None and self.mode == mode:
                        if self._ready():
                            return self._guarded_client()
                    self.stop()
                    launching = True
                    self._spawn(mode)
                    child, connection = self.process, self.connection
                deadline = time.monotonic()+18
                while time.monotonic() < deadline:
                    check_cancelled(cancelled)
                    with self.lock:
                        if self.process is not child:
                            raise Cancelled()
                        ready = listening(child, mode, self.port)
                    if ready:
                        try:
                            version = connection.request(timeout=1)
                        except ValueError:
                            version = ''
                        if version.strip() == 'MatriX.152':
                            with self.lock:
                                check_cancelled(cancelled)
                                if self.process is not child:
                                    raise Cancelled()
                                self._validate(mode)
                                threading.Thread(target=self._watch, args=(child,connection), daemon=True).start()
                                return self._guarded_client()
                    cancelled.wait(.12)
                raise ValueError("TorrServer не подтвердил готовность за 18 секунд.")
            except Exception as exc:
                if launching:
                    # No other launch can replace this child while starting is held.
                    # Also release a temporary directory from a partial _spawn.
                    self.stop()
                if isinstance(exc, OSError):
                    raise ValueError("Не удалось запустить TorrServer. Проверьте установку и права Windows.") from None
                raise

    def _guarded_client(self):
        child = self.process
        def check_owner():
            with self.lock:
                if child is not self.process or child.poll() is not None or not self._ready():
                    raise ValueError("TorrServer остановлен. Откройте видео заново.")
        self.connection.check_owner = check_owner
        return self.connection

    def stats_client(self,connection):
        """Validate the same listener without changing process lifetime on a missed sample."""
        from copy import copy
        observer = copy(connection)
        def check_owner():
            with self.lock:
                if (connection is not self.connection or self.process is None
                        or not listening(self.process,self.mode,self.port)):
                    raise ValueError("Нет данных о загрузке.")
        observer.check_owner = check_owner
        return observer

    def _ready(self):
        try:
            return listening(self.process, self.mode, self.port)
        except ValueError:
            self.stop()
            raise

    def _watch(self, child, connection):
        while True:
            time.sleep(.5)
            with self.lock:
                if self.process is not child:
                    break
                try:
                    if self._ready():
                        continue
                except ValueError:
                    pass
                self.stop()
                break
        if self.on_loss:
            self.on_loss(connection)

    def stop(self):
        with self.lock:
            if self.group:
                self.group.close()
                self.group = None
            if self.process:
                if self.process.poll() is None:
                    self.process.terminate()
                self.process.wait(timeout=5)
                self.process = None
            if self.temp:
                self.temp.cleanup()
                self.temp = None
            self.mode = self.connection = None

    def close(self):
        with self.lock:
            self.closed = True
            self.stop()
