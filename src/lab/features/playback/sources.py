"""The TorrServer /torrents + /stream protocol already used by Kadr's player.py."""
import base64
import ipaddress
import json
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import ProxyHandler, HTTPRedirectHandler, Request, build_opener


VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".mov", ".webm", ".m4v", ".ts", ".m2ts", ".mpg", ".mpeg", ".wmv", ".vob"}


class Cancelled(Exception):
    pass


def check_cancelled(event):
    if event.is_set():
        raise Cancelled()


def validate_magnet(value):
    if not isinstance(value, str) or len(value) > 16384 or any(ord(c) < 32 for c in value):
        raise ValueError("Вставьте корректную magnet-ссылку.")
    value = value.strip()
    url = urlsplit(value)
    topics = parse_qs(url.query).get("xt", [])
    if url.scheme != "magnet" or not any(
        re.fullmatch(r"urn:btih:(?:[a-fA-F0-9]{40}|[a-zA-Z2-7]{32})", t)
        or re.fullmatch(r"urn:btmh:1220[a-fA-F0-9]{64}", t) for t in topics
    ):
        raise ValueError("В magnet-ссылке не найден корректный идентификатор раздачи.")
    return value


def safe_magnet(value):
    """Pass just an info hash and explicit HTTP(S) trackers, never alternate sources."""
    query = parse_qs(urlsplit(validate_magnet(value)).query)
    hashes = query["xt"]
    if len(hashes) != 1:
        raise ValueError("В безопасном режиме нужна ссылка на одну раздачу.")
    trackers = []
    for address in query.get("tr", []):
        if any(c.isspace() or ord(c) < 32 for c in address) or "\\" in address:
            continue
        try:
            url = urlsplit(address)
            host = (url.hostname or "").lower().rstrip(".")
            if (url.scheme not in ("http", "https") or not host or url.username is not None
                    or url.fragment or url.port == 0 or host.endswith((".local", ".localhost"))):
                continue
            try:
                if not ipaddress.ip_address(host).is_global:
                    continue
            except ValueError:
                if "." not in host or not host[-1].isalpha():
                    continue
        except ValueError:
            continue
        trackers.append(address)
    if not trackers:
        raise ValueError("Безопасный режим требует HTTP- или HTTPS-трекер. Попробуйте пример или другую ссылку.")
    return "magnet:?" + urlencode({"xt":hashes, "tr":trackers}, doseq=True, safe=":")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("TorrServe перенаправляет запрос. Укажите конечный адрес в настройках.")


class TorrServer:
    def __init__(self, config):
        self.check_owner = lambda: None
        self.base = config["torrserver_url"]
        if not self.base:
            raise ValueError("Укажите адрес TorrServe на странице настроек.")
        self.headers = {}
        if config["username"] or config["password"]:
            pair = (config["username"] + ":" + config["password"]).encode("utf-8")
            self.headers["Authorization"] = "Basic " + base64.b64encode(pair).decode("ascii")

    def request(self, payload=None, *, timeout=12):
        self.check_owner()
        headers = dict(self.headers)
        if payload is not None:
            headers["Content-Type"] = "application/json"
        request = Request(self.base + ("/echo" if payload is None else "/torrents"),
                          data=None if payload is None else json.dumps(payload).encode("utf-8"), headers=headers)
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=timeout) as response:
                raw = response.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise ValueError("Слишком большой ответ TorrServe.")
            return raw.decode("utf-8") if payload is None else json.loads(raw)
        except HTTPError as exc:
            exc.close()
            if exc.code in (401, 403):
                raise ValueError("TorrServe отказал в доступе. Проверьте логин и пароль.") from None
            raise ValueError("TorrServe вернул ошибку HTTP " + str(exc.code) + ".") from None
        except (URLError, TimeoutError, OSError):
            raise ValueError("TorrServe недоступен. Проверьте адрес и подключение.") from None
        except (UnicodeError, json.JSONDecodeError):
            raise ValueError("TorrServe вернул непонятный ответ. Проверьте адрес.") from None

    def resolve(self, magnet, cancelled):
        check_cancelled(cancelled)
        info = self.request(dict(action="add", link=validate_magnet(magnet), save_to_db=False))
        check_cancelled(cancelled)
        if not isinstance(info, dict) or not re.fullmatch(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})", str(info.get("hash", ""))):
            raise ValueError("TorrServe не вернул идентификатор раздачи.")
        torrent_hash = info["hash"]
        deadline = time.monotonic() + 60
        while not info.get("file_stats"):
            if time.monotonic() >= deadline:
                raise ValueError("TorrServe пока не получил список файлов. Проверьте доступность раздачи и повторите запуск.")
            if cancelled.wait(.5):
                raise Cancelled()
            info = self.request(dict(action="get", hash=torrent_hash))
            check_cancelled(cancelled)
            if not isinstance(info, dict):
                raise ValueError("TorrServe вернул неверный список файлов.")
        files = []
        for entry in info["file_stats"]:
            if not isinstance(entry, dict):
                continue
            name, index = entry.get("path"), entry.get("id")
            if isinstance(name, str) and Path(name).suffix.lower() in VIDEO_EXTENSIONS and type(index) is int and index > 0:
                files.append(dict(index=index, name=name, size=max(0, int(entry.get("length") or 0))))
        if not files:
            raise ValueError("В этой раздаче не найдено видео.")
        return torrent_hash, files

    def prebuffer(self, torrent_hash, index, size, cancelled, progress):
        """Warm the server cache and count actual bytes of the selected file."""
        total = min(size, 2 * 1024 * 1024)
        if not total:
            raise ValueError("TorrServer не сообщил размер видео.")
        check_cancelled(cancelled)
        progress(0, total)
        req = Request(self.stream_url(torrent_hash, index),
                      headers={**self.headers, "Range": f"bytes=0-{total-1}"})
        deadline = time.monotonic() + 60
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=25) as response:
                if response.status != 206 or response.headers.get("Content-Range") != f"bytes 0-{total-1}/{size}":
                    raise ValueError("Сервер не подтвердил диапазон байтов выбранного видео.")
                count = 0
                while count < total:
                    check_cancelled(cancelled)
                    if time.monotonic() > deadline:
                        raise TimeoutError()
                    block = response.read(min(65536, total - count))
                    if not block:
                        raise OSError()
                    count += len(block)
                    progress(count, total)
        except OSError:
            raise ValueError("Не удалось заполнить буфер видео. Проверьте доступность раздачи и повторите запуск.") from None

    def stream_url(self, torrent_hash, index):
        self.check_owner()
        return self.base + "/stream?" + urlencode(dict(link=torrent_hash, index=index, play=""))
