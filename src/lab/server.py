"""Loopback lab HTTP, media transport and explicitly mapped browser assets."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json,logging,os,re,secrets,threading
from pathlib import Path
from lab.assets import ASSETS
from lab.features.playback.browser import serve_remote

CONTENT_POLICY = ("default-src 'self'; connect-src 'self'; img-src 'self' data:; "
                  "object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
# The embedded browser draws its annotation cursor and markers with this stylesheet.
# Pin the exact CSS so other inline styles and scripts remain blocked.
PAGE_POLICY = CONTENT_POLICY + "; style-src-elem 'self' 'sha256-ZzewhgBFITQeUHvM5w6+OEK1cxiNvPd1ERZK8Kga1C8='"

def create_server(app, port=0):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send(self, code, value, content_type="application/json; charset=utf-8", headers=None):
            body = json.dumps(value, ensure_ascii=False).encode("utf-8") if not isinstance(value, bytes) else value
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            for name,value in (headers or {}).items(): self.send_header(name,value)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", PAGE_POLICY if self.path == "/" and code == 200 else CONTENT_POLICY)
            self.end_headers()
            try:
                if self.command != "HEAD":
                    self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def valid_host(self):
            return self.headers.get("Host") == "127.0.0.1:" + str(self.server.server_port)

        def media(self):
            expected = "http://127.0.0.1:" + str(self.server.server_port)
            if self.headers.get("Origin") not in (None, expected):
                return self.send(403, dict(error="Доступ запрещён."))
            parts = self.path.split("/")
            with app.lock:
                job = app.job
                if len(parts) != 4 or not job or job["view"]["id"] != parts[2] or job["cancelled"].is_set():
                    return self.send(410, dict(error="Просмотр завершён."))
                layer = job.get("layers", {}).get(parts[3])
                if job["view"].get("target") != "browser" or not job.get("media_key") or (not layer and not secrets.compare_digest(parts[3], job["media_key"])):
                    return self.send(403, dict(error="Доступ запрещён."))
            if job.get("remote_url"):
                return serve_remote(self, app, job)
            path, signature = layer or (Path(job["source"]), job["file_signature"])
            try:
                stream = path.open("rb")
            except OSError:
                if layer:
                    return self.send(404, dict(error="Дорожка больше недоступна."))
                app.publish(job, stage="error", message="Видеофайл больше недоступен. Откройте его заново.")
                return self.send(404, dict(error="Видеофайл больше недоступен."))
            with stream:
                info = os.fstat(stream.fileno())
                if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != signature:
                    if layer:
                        return self.send(409, dict(error="Дорожка изменилась. Откройте видео заново."))
                    app.publish(job, stage="error", message="Видеофайл изменился. Откройте его заново.")
                    return self.send(409, dict(error="Видеофайл изменился."))
                size = info.st_size
                start, end, code = 0, size - 1, 200
                interval = self.headers.get("Range") if self.command == "GET" else None
                if interval:
                    match = re.fullmatch(r"bytes=(\d*)-(\d*)", interval) if len(interval) < 128 else None
                    if match and (match[1] or match[2]):
                        if match[1]:
                            start = int(match[1])
                            end = min(int(match[2]), size - 1) if match[2] else size - 1
                        else:
                            start = max(0, size - int(match[2]))
                        valid = 0 <= start <= end < size
                    else:
                        valid = False
                    if not valid:
                        self.send_response(416)
                        self.send_header("Content-Range", "bytes */" + str(size))
                        self.send_header("Content-Length", "0")
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        return
                    code = 206
                length = max(0, end - start + 1)
                self.send_response(code)
                self.send_header("Content-Type", "audio/flac" if layer else "video/webm" if path.suffix.lower() == ".webm" else "video/mp4")
                self.send_header("Content-Length", str(length))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                if code == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                if self.command == "HEAD":
                    return
                stream.seek(start)
                try:
                    while length and not job["cancelled"].is_set():
                        chunk = stream.read(min(length, 256 * 1024))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        length -= len(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            if not self.valid_host():
                return self.send(403, dict(error="Доступ запрещён."))
            if self.path.startswith("/engine/"):
                return app.engine.serve(self)
            if self.path.startswith("/media/"):
                return self.media()
            files = ASSETS
            if self.path not in files:
                return self.send(404, dict(error="Не найдено."))
            name, mime = files[self.path]
            self.send(200, name.read_bytes(), mime + "; charset=utf-8")

        def do_POST(self):
            # Drain bounded request bodies before closing a rejected connection.
            self.connection.settimeout(5)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536:
                    return self.send(400, dict(error="Неверный размер запроса."))
                raw = self.rfile.read(size)
                if len(raw) != size:
                    return self.send(400, dict(error="Неполный запрос."))
            except (ValueError, OSError):
                return self.send(400, dict(error="Не удалось прочитать запрос."))
            expected = "http://127.0.0.1:" + str(self.server.server_port)
            if not self.valid_host() or self.headers.get("Origin") not in (None, expected) or not secrets.compare_digest(
                self.headers.get("X-Kadr-Token", ""), app.token
            ):
                return self.send(403, dict(error="Доступ запрещён. Откройте лабораторию через ярлык запуска."))
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.send(415, dict(error="Требуется JSON."))
            try:
                args = json.loads(raw)
                if not isinstance(args, dict) or not self.path.startswith("/api/"):
                    raise ValueError("Неверный запрос.")
                action = self.path[5:]
                if action == "shutdown":
                    self.send(200, dict(message="Лаборатория завершает работу."))
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                else:
                    self.send(200, app.dispatch(action, args))
            except ValueError as exc:
                self.send(400, dict(error=str(exc)))
            except (KeyError, TypeError):
                self.send(400, dict(error="Неверные параметры запроса."))
            except Exception:
                logging.error("Local API operation failed.")
                self.send(500, dict(error="Не удалось выполнить действие. Проверьте доступ к каталогу данных."))
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
