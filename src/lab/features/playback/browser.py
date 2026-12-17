"""Bounded same-origin relay for browser-readable TorrServer media."""
import re
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from lab.features.playback.sources import NoRedirect


def serve_remote(handler, app, job):
    headers = dict(job["remote_headers"])
    interval = handler.headers.get("Range")
    if interval:
        if len(interval) > 128 or not re.fullmatch(r"bytes=[0-9]*-[0-9]*", interval):
            return handler.send(400, dict(error="Неподдерживаемый диапазон видео."))
        headers["Range"] = interval
    request = Request(job["remote_url"], headers=headers, method=handler.command)
    try:
        job["client"].check_owner()
        response = build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=15)
    except HTTPError as error:
        code = error.code
        content_range = error.headers.get("Content-Range", "")
        error.close()
        if code == 416 and re.fullmatch(r"bytes \*/[0-9]+", content_range):
            handler.send_response(416)
            handler.send_header("Content-Range", content_range)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        app.publish(job, stage="error", message="TorrServer не разрешил чтение выбранного видео.")
        return handler.send(502, dict(error="Не удалось прочитать поток TorrServer."))
    except (OSError, ValueError, URLError, HTTPException):
        app.publish(job, stage="error", message="Не удалось подключиться к потоку TorrServer.")
        return handler.send(502, dict(error="Не удалось подключиться к потоку TorrServer."))
    with response:
        code = response.status
        length = response.headers.get("Content-Length")
        content_range = response.headers.get("Content-Range", "")
        if code not in (200, 206) or (code == 206 and not re.fullmatch(r"bytes [0-9]+-[0-9]+/[0-9]+", content_range)):
            app.publish(job, stage="error", message="TorrServer вернул некорректный ответ для видео.")
            return handler.send(502, dict(error="Некорректный ответ источника видео."))
        handler.send_response(code)
        handler.send_header("Content-Type", job["media_type"])
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Referrer-Policy", "no-referrer")
        handler.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if length is not None and length.isdecimal():
            handler.send_header("Content-Length", str(int(length)))
        if code == 206:
            handler.send_header("Content-Range", content_range)
        handler.end_headers()
        if handler.command == "HEAD":
            return
        remaining = int(length) if length is not None and length.isdecimal() else None
        while not job["cancelled"].is_set():
            try:
                chunk = response.read(64 * 1024)
            except (OSError, HTTPException):
                app.publish(job, stage="error", message="Поток TorrServer прервался.")
                break
            if not chunk:
                if remaining is not None and remaining > 0:
                    app.publish(job, stage="error", message="Поток TorrServer прервался до получения всех данных.")
                break
            if remaining is not None:
                remaining -= len(chunk)
            try:
                handler.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                break
