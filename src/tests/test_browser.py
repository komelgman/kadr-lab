"""HTTP media and lifecycle checks for browser playback."""
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from lab.application import Application
from lab.server import create_server


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.video = self.root / "сцена с пробелом.mp4"
        self.video.write_bytes(b"0123456789abcdef")
        self.app = Application(self.root / "data", self.root)
        self.addCleanup(self.app.stop)
        self.server = create_server(self.app)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:" + str(self.server.server_port)

    def request(self, route, body=None, headers=None, method=None):
        values = {"X-Kadr-Token": self.app.token, "Content-Type": "application/json"}
        values.update(headers or {})
        data = None if body is None else json.dumps(body).encode()
        request = Request(self.base + route, data=data, headers=values, method=method)
        try:
            response = urlopen(request, timeout=3)
        except HTTPError as error:
            response = error
        with response:
            return response.status, response.headers, response.read()

    def api(self, action, body):
        status, _, data = self.request("/api/" + action, body)
        self.assertEqual(status, 200, data.decode())
        return json.loads(data)

    def start(self):
        return self.api("play/browser", {"path": str(self.video)})["playback"]

    def test_browser_needs_no_mpv_and_serves_selected_bytes(self):
        view = self.start()
        self.assertEqual(view["target"], "browser")
        self.assertNotIn(str(self.root), json.dumps(self.app.state()))
        status, headers, body = self.request(view["media_url"])
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "video/mp4")
        self.assertEqual(headers["Accept-Ranges"], "bytes")
        self.assertEqual(body, b"0123456789abcdef")
        status, headers, body = self.request(view["media_url"], method="HEAD")
        self.assertEqual((status, headers["Content-Length"], body), (200, "16", b""))

    def test_separated_tracks_are_scoped_to_one_local_preview(self):
        background = self.root / 'background.flac'
        background.write_bytes(b'fLaCmusic')
        (self.root / 'vocals.flac').write_bytes(b'fLaCspeech')
        self.assertFalse(self.start().get("layers"))
        self.video = self.root / 'preview.mp4'
        self.video.write_bytes(b'clip')
        view = self.start()
        layers = view.get("layers", {})
        self.assertEqual(set(layers), {'speech', 'background'})
        url = layers['background']
        self.assertEqual(self.request(url,headers={'Origin':'https://other.invalid'})[0],403)
        self.assertEqual(self.request(url,headers={'Range':'bytes=4-8'})[2],b'music')
        self.assertEqual(self.request(layers['speech'])[2],b'fLaCspeech')
        background.write_bytes(b'fLaCreplaced')
        self.assertEqual(self.request(url)[0],409)
        self.assertEqual(self.request(view['media_url'])[0],200)
        self.start()
        self.assertEqual(self.request(layers['speech'])[0],410)

    def test_byte_ranges_and_invalid_range(self):
        url = self.start()["media_url"]
        for value, content, interval in [
            ("bytes=2-5", b"2345", "bytes 2-5/16"),
            ("bytes=12-", b"cdef", "bytes 12-15/16"),
            ("bytes=-3", b"def", "bytes 13-15/16"),
        ]:
            with self.subTest(value=value):
                status, headers, body = self.request(url, headers={"Range": value})
                self.assertEqual((status, body, headers["Content-Range"]), (206, content, interval))
                self.assertEqual(int(headers["Content-Length"]), len(content))
        for value in ["bytes=16-", "bytes=4-2", "bytes=0-1,4-5", "bytes=-0", "bytes=invalid"]:
            with self.subTest(value=value):
                status, headers, _ = self.request(url, headers={"Range": value})
                self.assertEqual(status, 416)
                self.assertEqual(headers["Content-Range"], "bytes */16")

    def test_media_permission_and_stopped_url(self):
        old = self.start()
        bad_url = old["media_url"][:-1] + ("a" if old["media_url"][-1] != "a" else "b")
        self.assertEqual(self.request(bad_url)[0], 403)
        self.assertEqual(self.request(old["media_url"], headers={"Origin": "https://attacker.invalid"})[0], 403)
        self.api("play/stop", {"job": old["id"]})
        self.assertEqual(self.request(old["media_url"])[0], 410)

    def test_state_validation_and_late_update(self):
        old = self.start()
        self.api("play/browser-state", {"job": old["id"], "stage": "paused",
                                       "position": 2.5, "duration": 10, "buffered": 3})
        view = self.app.state()["playback"]
        self.assertEqual((view["stage"], view["position"], view["duration"]), ("paused", 2.5, 10))
        for fields in [{"position": -1}, {"duration": float("nan")}, {"stage": "playing", "position": True},
                       {"stage": "anything"}, {"message": "path secret"}]:
            with self.subTest(fields=fields):
                status, _, _ = self.request("/api/play/browser-state", dict(job=old["id"], **fields))
                self.assertEqual(status, 400)
        new = self.start()
        self.api("play/browser-state", {"job": old["id"], "stage": "error", "position": 9})
        self.assertEqual(self.app.state()["playback"]["id"], new["id"])
        self.assertNotEqual(self.app.state()["playback"]["stage"], "error")
        self.assertEqual(self.request(old["media_url"])[0], 410)

    def test_unsupported_container_does_not_replace_current_view(self):
        view = self.start()
        other = self.root / "unsupported.mkv"
        other.write_bytes(b"not browser media")
        status, _, _ = self.request("/api/play/browser", {"path": str(other)})
        self.assertEqual(status, 400)
        self.assertEqual(self.app.state()["playback"]["id"], view["id"])


    def test_browser_does_not_decrypt_torrserver_settings(self):
        with patch.object(self.app.settings, "read", side_effect=ValueError("DPAPI unavailable")):
            self.start()

    def test_changed_file_is_not_served_as_old_media(self):
        view = self.start()
        self.video.write_bytes(b"replacement")
        self.assertEqual(self.request(view["media_url"])[0], 409)

    def test_stop_after_end_closes_source(self):
        view = self.start()
        self.api("play/browser-state", {"job": view["id"], "stage": "ended"})
        stopped = self.api("play/stop", {"job": view["id"]})["playback"]
        self.assertEqual(stopped["stage"], "cancelled")
        self.assertNotIn("media_url", stopped)
        self.assertEqual(self.request(view["media_url"])[0], 410)

    def test_browser_owner_prevents_other_tab_updates(self):
        view = self.api("play/browser", {"path": str(self.video), "owner": "tab-a"})["playback"]
        self.assertEqual(view.get("owner"), "tab-a")
        status, _, _ = self.request("/api/play/browser-state", {"job": view["id"], "owner": "tab-b",
                                                               "stage": "playing", "position": 7})
        self.assertEqual(status, 400)
        self.assertEqual(self.app.state()["playback"]["position"], 0)

    def test_parallel_starts_cancel_previous_job(self):
        (self.root / "bin").mkdir()
        (self.root / "bin/mpv.exe").touch()
        barrier = threading.Barrier(2)
        original_stop = self.app.playback.stop
        def simultaneous_stop(*args, **kwargs):
            result = original_stop(*args, **kwargs)
            barrier.wait(timeout=3)
            return result
        jobs = []
        failures = []
        def start():
            try:
                self.app.start("local", str(self.video))
            except Exception as error:
                failures.append(error)
        with patch.object(self.app.playback, "stop", side_effect=simultaneous_stop), patch.object(self.app.playback, "run", side_effect=lambda job, work: jobs.append(job)):
            workers = [threading.Thread(target=start) for _ in range(2)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=5)
        self.assertFalse(failures)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(sum(not job["cancelled"].is_set() for job in jobs), 1)


    def test_independent_local_target_and_file_selection(self):
        view = self.api("play/start", {"kind":"local", "source":str(self.video),
                                       "target":"browser", "owner":"tab"})["playback"]
        self.assertEqual(view["target"], "browser")
        for fields in [{"kind":"local","source":str(self.video),"target":"invalid"},
                       {"kind":"torrent","source":"bad","target":"browser"}]:
            status, _, _ = self.request("/api/play/start", fields)
            self.assertEqual(status, 400)
            self.assertEqual(self.app.state()["playback"]["id"],view["id"])

    def test_file_selection_and_cancel_do_not_start_playback(self):
        with patch("lab.features.playback.service.select_video", create=True, return_value=str(self.video)):
            chosen = self.api("source/local/select", {})
        self.assertEqual(chosen["path"],str(self.video))
        self.assertEqual(self.app.state()["playback"]["stage"],"idle")
        with patch("lab.features.playback.service.select_video", create=True, return_value=None):
            self.assertIsNone(self.api("source/local/select", {})["path"])

    def test_torrent_browser_relays_range_without_exposing_auth(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from unittest.mock import patch
        import base64
        calls = []
        class Source(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                calls.append((self.headers.get("Authorization"),self.headers.get("Range")))
                self.send_response(206)
                self.send_header("Content-Type","video/mp4")
                self.send_header("Content-Length","4")
                self.send_header("Content-Range","bytes 2-5/16")
                self.end_headers()
                self.wfile.write(b"2345")
        upstream=ThreadingHTTPServer(("127.0.0.1",0),Source)
        threading.Thread(target=upstream.serve_forever,daemon=True).start()
        self.addCleanup(upstream.server_close)
        self.addCleanup(upstream.shutdown)
        config=dict(torrserver_url="http://127.0.0.1:"+str(upstream.server_port),
                    username="user",password="private-password",mpv_path="missing.exe")
        with patch.object(self.app.settings,"read",return_value=config), patch("lab.features.playback.sources.TorrServer.resolve",
                return_value=("b"*40,[dict(index=1,name="folder/video.mp4",size=16)])):
            self.api("play/start", {"kind":"torrent","source":"magnet:?xt=urn:btih:"+"a"*40,
                                   "target":"browser","owner":"tab"})
            import time
            for _ in range(100):
                view=self.app.state()["playback"]
                if view.get("media_url") or view["stage"]=="error": break
                time.sleep(.02)
            self.assertIn("media_url",view)
            self.assertNotIn("private-password",json.dumps(view))
            status,headers,body=self.request(view["media_url"],headers={"Range":"bytes=2-5"})
            self.assertEqual((status,headers["Content-Range"],body),(206,"bytes 2-5/16",b"2345"))
            self.assertEqual(calls, [("Basic "+base64.b64encode(b"user:private-password").decode(),"bytes=2-5")])
            self.api("play/stop",{"job":view["id"]})
            self.assertEqual(self.request(view["media_url"])[0],410)


    def test_media_before_torrent_resolution_is_rejected_cleanly(self):
        entered,release=threading.Event(),threading.Event()
        def resolve(*args):
            entered.set()
            release.wait(3)
            return "b"*40,[dict(index=1,name="video.mp4",size=16)]
        config=dict(torrserver_url="http://127.0.0.1:1",username="",password="",mpv_path="missing.exe")
        with patch.object(self.app.settings,"read",return_value=config), patch("lab.features.playback.sources.TorrServer.resolve",side_effect=resolve):
            view=self.api("play/start",{"kind":"torrent","source":"magnet:?xt=urn:btih:"+"a"*40,
                                        "target":"browser"})["playback"]
            self.assertTrue(entered.wait(2))
            try:
                status=self.request("/media/"+view["id"]+"/not-ready")[0]
            except OSError:
                status=0
            finally:
                release.set()
            self.assertEqual(status,403)

    def test_browser_error_preserves_source_diagnostic(self):
        view=self.start()
        self.app.publish(self.app.job,stage="error",message="Поток TorrServer прервался.")
        state=self.api("play/browser-state",{"job":view["id"],"stage":"error"})
        self.assertEqual(state["playback"]["message"],"Поток TorrServer прервался.")

    def test_truncated_torrent_response_reports_source_failure(self):
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        from http.client import IncompleteRead
        import time
        class Source(BaseHTTPRequestHandler):
            def log_message(self,*_): pass
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length","16")
                self.end_headers()
                self.wfile.write(b"1234")
        upstream=ThreadingHTTPServer(("127.0.0.1",0),Source)
        threading.Thread(target=upstream.serve_forever,daemon=True).start()
        self.addCleanup(upstream.server_close)
        self.addCleanup(upstream.shutdown)
        config=dict(torrserver_url="http://127.0.0.1:"+str(upstream.server_port),
                    username="",password="",mpv_path="missing.exe")
        with patch.object(self.app.settings,"read",return_value=config), patch("lab.features.playback.sources.TorrServer.resolve",
                return_value=("b"*40,[dict(index=1,name="video.mp4",size=16)])):
            self.api("play/start",{"kind":"torrent","source":"magnet:?xt=urn:btih:"+"a"*40,"target":"browser"})
            for _ in range(100):
                view=self.app.state()["playback"]
                if view.get("media_url"): break
                time.sleep(.02)
            try:
                self.request(view["media_url"])
            except IncompleteRead:
                pass
            for _ in range(100):
                if self.app.state()["playback"]["stage"]=="error": break
                time.sleep(.01)
            self.assertEqual(self.app.state()["playback"]["stage"],"error")
            self.assertIn("TorrServer",self.app.state()["playback"]["message"])

    def test_browser_source_settings_do_not_need_mpv(self):
        saved=self.app.settings.save({"torrserver_url":"http://127.0.0.1:12345"})
        self.assertEqual(saved["torrserver_url"],"http://127.0.0.1:12345")
        with patch("lab.features.playback.sources.TorrServer.request",return_value="version"):
            checked=self.app.dispatch("settings/check",{})
        self.assertIn("TorrServe",checked["message"])
