import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from lab.application import Application
from lab.server import create_server
from lab.features.playback.sources import Cancelled, TorrServer, validate_magnet
from lab.features.settings.store import Settings, server_url

MAGNET = "magnet:?xt=urn:btih:" + "a" * 40


def wait_for(check, seconds=3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(.02)
    raise AssertionError("Timed out waiting for state")


class FakeMPV:
    played = []
    def __init__(self, config):
        self.config = dict(config)
    def play(self, source, headers, cancelled, update):
        self.played.append((source, headers, self.config))
        update(stage="playing", message="playing", position=2, duration=10)
        cancelled.wait(3)
    def stop(self):
        pass


class LabTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "bin").mkdir()
        (self.root / "bin/mpv.exe").touch()
        self.video = self.root / "сцена с пробелом.mp4"
        self.video.touch()
        self.app = Application(self.root / "data", self.root)
        self.addCleanup(self.app.stop)
        FakeMPV.played = []

    @patch("lab.features.playback.service.MPV", FakeMPV)
    def test_mpv_resume_at_position_is_paused_and_scoped_to_one_launch(self):
        args=dict(kind='local',source=str(self.video),target='mpv',owner='new')
        for invalid in (True,-1,float('nan'),"4.0",100000):
            with self.assertRaises(ValueError):
                self.app.dispatch('play/start',dict(args,paused_at_s=invalid))
        self.app.dispatch('play/start',dict(args,paused_at_s=4.125))
        wait_for(lambda:len(FakeMPV.played)==1)
        self.assertEqual(FakeMPV.played[0][2].get('paused_at_s'),4.125)
        self.assertNotIn('paused_at_s',self.app.settings.read())

    def test_settings_encrypt_password_and_preserve_when_blank(self):
        public = self.app.settings.save(dict(torrserver_url="http://localhost:8090/", username="test", password="secret-123"))
        self.assertEqual(public["password"], "")
        self.assertTrue(public["password_saved"])
        self.assertNotIn("secret-123", self.app.settings.path.read_text(encoding="utf-8"))
        self.app.settings.save(dict(password="", username="next"))
        self.assertEqual(self.app.settings.read()["password"], "secret-123")
        self.app.settings.save(dict(clear_password=True))
        self.assertFalse(self.app.settings.read(public=True)["password_saved"])

    def test_invalid_setting_does_not_replace_saved_settings(self):
        self.app.settings.save(dict(username="before"))
        before = self.app.settings.path.read_bytes()
        with self.assertRaises(ValueError):
            self.app.settings.save(dict(mpv_path="missing.exe", username="after"))
        self.assertEqual(self.app.settings.path.read_bytes(), before)

    def test_changed_origin_requires_explicit_new_password(self):
        self.app.settings.save(dict(torrserver_url="http://old-server:8090", username="user", password="secret"))
        before = self.app.settings.path.read_bytes()
        with self.assertRaises(ValueError):
            self.app.settings.save(dict(torrserver_url="http://new-server:8090", password=""))
        self.assertEqual(self.app.settings.path.read_bytes(), before)
        self.app.settings.save(dict(torrserver_url="http://new-server:8090", password="new-secret"))
        self.assertEqual(self.app.settings.read()["password"], "new-secret")

    def test_failed_connection_check_keeps_saved_settings(self):
        self.app.settings.save(dict(torrserver_url="http://old-server:8090"))
        before = self.app.settings.path.read_bytes()
        with patch("lab.features.playback.sources.TorrServer.request", side_effect=ValueError("Unavailable")):
            with self.assertRaises(ValueError):
                self.app.dispatch("settings/check", dict(torrserver_url="http://other-server:8090"))
        self.assertEqual(self.app.settings.path.read_bytes(), before)
        with patch("lab.features.playback.sources.TorrServer.request", autospec=True, side_effect=lambda client: client.base):
            result = self.app.dispatch("settings/check", dict(torrserver_url="http://other-server:8090"))
        self.assertEqual(result["version"], "http://other-server:8090")
        self.assertEqual(self.app.settings.path.read_bytes(), before)

    def test_url_and_magnet_boundaries(self):
        for url in ("file:///c:/x", "http://user:pass@localhost:8090", "http://localhost:99999", "https://host/?secret=x"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                server_url(url)
        for link in ("https://example.org/file.torrent", "magnet:bad", "magnet:?xt=urn:btih:xyz"):
            with self.subTest(link=link), self.assertRaises(ValueError):
                validate_magnet(link)
        self.assertEqual(validate_magnet(MAGNET), MAGNET)

    @patch("lab.features.playback.service.MPV", FakeMPV)
    def test_local_play_does_not_need_torrserver(self):
        self.app.start("local", str(self.video))
        wait_for(lambda: self.app.state()["playback"]["stage"] == "playing")
        self.assertEqual(Path(FakeMPV.played[0][0]), self.video)
        self.assertEqual(FakeMPV.played[0][1], {})

    @patch("lab.features.playback.service.MPV", FakeMPV)
    @patch("lab.features.playback.sources.TorrServer.resolve", return_value=("b" * 40, [dict(index=2, name="video.mkv", size=123)]))
    def test_single_file_autoplays(self, resolve):
        self.app.settings.save(dict(torrserver_url="http://localhost:8090"))
        self.app.start("torrent", MAGNET)
        wait_for(lambda: len(FakeMPV.played) == 1)
        self.assertIn("index=2&play=", FakeMPV.played[0][0])

    @patch("lab.features.playback.service.MPV", FakeMPV)
    @patch("lab.features.playback.sources.TorrServer.resolve", return_value=("b" * 40, [
        dict(index=2, name="one.mkv", size=123), dict(index=4, name="two.mkv", size=456)]))
    def test_multiple_files_require_valid_selection(self, resolve):
        self.app.settings.save(dict(torrserver_url="http://localhost:8090"))
        state = self.app.start("torrent", MAGNET)
        wait_for(lambda: self.app.state()["playback"]["stage"] == "choosing")
        self.assertEqual(FakeMPV.played, [])
        with self.assertRaises(ValueError):
            self.app.choose(state["playback"]["id"], 3)
        self.app.choose(state["playback"]["id"], 4)
        wait_for(lambda: len(FakeMPV.played) == 1)
        self.assertIn("index=4&play=", FakeMPV.played[0][0])

    @patch("lab.features.playback.service.MPV", FakeMPV)
    def test_cancel_discards_late_metadata(self):
        entered, release = threading.Event(), threading.Event()
        def resolve(*_):
            entered.set()
            release.wait(2)
            return "a" * 40, [dict(index=1, name="old.mp4", size=123)]
        self.app.settings.save(dict(torrserver_url="http://localhost:8090"))
        with patch("lab.features.playback.sources.TorrServer.resolve", side_effect=resolve):
            old = self.app.start("torrent", MAGNET)["playback"]["id"]
            self.assertTrue(entered.wait(2))
            self.app.stop(old)
            self.app.start("local", str(self.video))
            release.set()
            wait_for(lambda: len(FakeMPV.played) == 1)
            time.sleep(.1)
            self.assertEqual(len(FakeMPV.played), 1)
            self.assertEqual(Path(FakeMPV.played[0][0]), self.video)
            self.app.stop(old)
            self.assertEqual(self.app.state()["playback"]["stage"], "playing")

    @patch("lab.features.playback.service.MPV", FakeMPV)
    def test_running_job_keeps_settings_snapshot(self):
        self.app.start("local", str(self.video))
        wait_for(lambda: len(FakeMPV.played) == 1)
        self.app.settings.save(dict(torrserver_url="http://new-server:8090"))
        self.assertEqual(FakeMPV.played[0][2]["torrserver_url"], "")

    def test_denied_requests_receive_http_response(self):
        server=create_server(self.app)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base="http://127.0.0.1:"+str(server.server_port)
        for index in range(100):
            request=Request(base+"/api/state",data=b"{}",headers={"Content-Type":"application/json"})
            try:
                response=urlopen(request,timeout=3)
            except HTTPError as error:
                response=error
            except OSError as error:
                self.fail("Rejected request lost HTTP response: "+str(error))
            with response:
                self.assertEqual(response.status,403)
                response.read()

    def test_annotation_styles_are_pinned_to_the_html_document(self):
        server = create_server(self.app)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:" + str(server.server_port)
        for path in ("/", "/app.js"):
            with urlopen(base + path, timeout=3) as response:
                policy = response.headers["Content-Security-Policy"]
            directives = [entry.strip() for entry in policy.split(";")]
            self.assertIn("default-src 'self'", directives)
            self.assertNotIn("unsafe-inline", policy)
            styles = [rule for rule in directives if rule.startswith("style-src")]
            expected = "style-src-elem 'self' 'sha256-ZzewhgBFITQeUHvM5w6+OEK1cxiNvPd1ERZK8Kga1C8='"
            self.assertEqual(styles, [expected] if path == "/" else [])

    def test_http_security_and_errors(self):
        server = create_server(self.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:" + str(server.server_port)
        def call(token=None, origin=None, host=None, body=b"{}", action="state"):
            headers = {"Content-Type":"application/json"}
            if token is not None: headers["X-Kadr-Token"] = token
            if origin is not None: headers["Origin"] = origin
            if host is not None: headers["Host"] = host
            return urlopen(Request(base + "/api/" + action, data=body, headers=headers), timeout=3)
        for extra in ({}, {"token":"wrong"}, {"token":self.app.token, "origin":"https://attacker.invalid"},
                      {"token":self.app.token, "host":"attacker.invalid"}):
            with self.subTest(extra=extra), self.assertRaises(HTTPError) as error:
                call(**extra)
            self.assertEqual(error.exception.code, 403)
            error.exception.close()
        with call(token=self.app.token) as response:
            self.assertEqual(json.load(response)["app"], "kadr-lab")
        with self.assertRaises(HTTPError) as error:
            call(token=self.app.token, body=b"[]")
        self.assertEqual(error.exception.code, 400)
        error.exception.close()
        with self.assertRaises(HTTPError) as error:
            call(token=self.app.token, action="play/local", body=b'{"path":"not-a-file"}')
        self.assertEqual(error.exception.code, 400)
        error.exception.close()


class TorrServerTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.auth = "Basic " + base64.b64encode(b"user:password").decode()
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", "http://example.invalid/secret")
                self.end_headers()
            def do_POST(self):
                if self.headers.get("Authorization") != owner.auth:
                    self.send_response(401); self.end_headers(); return
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                owner.calls.append(body)
                if body["action"] == "add":
                    result = dict(hash="a" * 40, file_stats=[])
                else:
                    result = dict(hash="a" * 40, file_stats=[
                        dict(id=1, path="subtitle.srt", length=2),
                        dict(id=2, path="video.mkv", length=123),
                        dict(id=True, path="bad.mp4", length=2)])
                raw = json.dumps(result).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
        self.server = ThreadingHTTPServer(("127.0.0.1",0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.config = dict(torrserver_url="http://127.0.0.1:" + str(self.server.server_port), username="user", password="password")

    def test_real_http_metadata_poll_auth_and_filter(self):
        torrent_hash, files = TorrServer(self.config).resolve(MAGNET, threading.Event())
        self.assertEqual(torrent_hash, "a" * 40)
        self.assertEqual(files, [dict(index=2, name="video.mkv", size=123)])
        self.assertFalse(self.calls[0]["save_to_db"])
        self.assertEqual([c["action"] for c in self.calls], ["add","get"])

    def test_wrong_password_and_redirect_are_safe_errors(self):
        with self.assertRaisesRegex(ValueError, "доступе"):
            TorrServer(dict(self.config, password="wrong")).resolve(MAGNET, threading.Event())
        with self.assertRaisesRegex(ValueError, "перенаправляет"):
            TorrServer(self.config).request()

    def test_torrserver_auth_does_not_use_environment_proxy(self):
        with patch.dict("os.environ",{"http_proxy":"http://127.0.0.1:1"}), patch("urllib.request.proxy_bypass",return_value=False):
            torrent_hash,files=TorrServer(self.config).resolve(MAGNET,threading.Event())
        self.assertEqual(torrent_hash,"a"*40)
        self.assertEqual(files[0]["name"],"video.mkv")

    def test_pre_cancel_makes_no_request(self):
        event = threading.Event(); event.set()
        with self.assertRaises(Cancelled):
            TorrServer(self.config).resolve(MAGNET, event)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
