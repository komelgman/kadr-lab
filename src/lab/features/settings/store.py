"""Local settings; the TorrServer password uses Windows DPAPI."""
import base64
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import threading
from urllib.parse import urlsplit


def protect(value, decrypt=False):
    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]
    raw = base64.b64decode(value) if decrypt else value.encode("utf-8")
    buffer = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    target = Blob()
    if decrypt:
        ok = ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target))
    else:
        ok = ctypes.windll.crypt32.CryptProtectData(ctypes.byref(source), "Kadr Lab", None, None, None, 1, ctypes.byref(target))
    if not ok:
        raise ValueError("Windows не удалось открыть защищённые настройки.")
    try:
        result = ctypes.string_at(target.data, target.size)
        return result.decode("utf-8") if decrypt else base64.b64encode(result).decode("ascii")
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(target.data, ctypes.c_void_p))


def server_url(value):
    value = value.strip().rstrip("/")
    if not value:
        return ""
    try:
        url = urlsplit(value)
        valid = url.scheme in ("http", "https") and url.hostname and not (
            url.username or url.password or url.query or url.fragment
        ) and (url.port is None or 0 < url.port < 65536)
    except ValueError:
        valid = False
    if not valid or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError("Укажите HTTP/HTTPS-адрес TorrServe без логина, пароля и параметров.")
    return value


def mpv_path(value):
    path = Path(value.strip().strip('"')).expanduser()
    if path.name.lower() != "mpv.exe" or not path.is_file():
        raise ValueError("Не найден mpv.exe. Проверьте путь на странице настроек.")
    return str(path.resolve())


class Settings:
    def __init__(self, path, bundled_mpv):
        self.path = Path(path)
        self.bundled_mpv = str(bundled_mpv)
        self.torrserver_exe = Path(bundled_mpv).parent / "TorrServer-windows-amd64.exe"
        self.lock = threading.RLock()

    def read(self, public=False):
        with self.lock:
            data = dict(torrserver_url="", username="", password="", mpv_path=self.bundled_mpv, lookahead_s=10)
            if self.path.exists():
                data.update(json.loads(self.path.read_text(encoding="utf-8")))
            bundled = self.torrserver_exe.is_file()
            data.setdefault("torrserver_mode", "safe" if bundled and not data["torrserver_url"] else "external")
            if public:
                data["torrserver_installed"] = bundled
                data["password_saved"] = bool(data["password"])
                data["password"] = ""
            elif data["password"]:
                data["password"] = protect(data["password"], decrypt=True)
            return data

    def preview(self, values):
        with self.lock:
            data = self.read()
            mode = values.get("torrserver_mode", data["torrserver_mode"])
            if mode not in ("safe", "standard", "external"):
                raise ValueError("Выберите режим TorrServer.")
            if mode != "external" and not self.torrserver_exe.is_file():
                raise ValueError("Установите TorrServer вместе с лабораторией или укажите свой сервер.")
            if mode == "standard":
                accepted = data["torrserver_mode"] == "standard" and data.get("network_consent") is True
                if not accepted and values.get("accept_risks") is not True:
                    raise ValueError("Для стандартного режима подтвердите сетевые риски.")
            data.update(torrserver_mode=mode, network_consent=mode == "standard")
            previous_url = urlsplit(data["torrserver_url"])
            previous_mpv = data["mpv_path"]
            seconds = values.get("lookahead_s", data["lookahead_s"])
            if type(seconds) not in (int, float) or not 0 <= seconds <= 86400:
                raise ValueError("Укажите доступ к звуку от 0 до 86 400 секунд.")
            data["lookahead_s"] = seconds
            for key in ("torrserver_url", "username", "password", "mpv_path"):
                if key not in values:
                    continue
                value = values[key]
                if not isinstance(value, str) or len(value) > 4096:
                    raise ValueError("Неверное значение настройки.")
                if key == "password" and not value:
                    continue
                data[key] = value if key == "password" else value.strip()
            if values.get("clear_password") is True:
                data["password"] = ""
            data["torrserver_url"] = server_url(data["torrserver_url"])
            if data["mpv_path"] and data["mpv_path"] != previous_mpv:
                data["mpv_path"] = mpv_path(data["mpv_path"])
            if ":" in data["username"] or any(ord(c) < 32 for c in data["username"]):
                raise ValueError("Логин не должен содержать двоеточие или перевод строки.")
            updated_url = urlsplit(data["torrserver_url"])
            old_origin = (previous_url.scheme, previous_url.hostname, previous_url.port or (443 if previous_url.scheme == "https" else 80))
            new_origin = (updated_url.scheme, updated_url.hostname, updated_url.port or (443 if updated_url.scheme == "https" else 80))
            if data["password"] and old_origin != new_origin and not values.get("password"):
                raise ValueError("Для нового адреса TorrServer введите пароль заново или удалите сохранённый.")
            return data

    def save(self, values):
        with self.lock:
            data = self.preview(values)
            if data["password"]:
                data["password"] = protect(data["password"])
            return self._write(data)

    def revoke(self):
        # Never require the old EXE, MPV path or a decryptable external password.
        with self.lock:
            data = json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
            if data.get("torrserver_mode") == "standard":
                data["torrserver_mode"] = "safe" if self.torrserver_exe.is_file() else "external"
            data["network_consent"] = False
            return self._write(data)

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.path)
        return self.read(public=True)
