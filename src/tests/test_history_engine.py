"""History through the real engine/API; models alone are substituted."""
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.request
import urllib.error
from unittest.mock import patch
from engine.audio_translation.sessions import SessionStore, APIError
from engine.server import create_server
from test_processing import FakePipeline
from test_streaming import StreamPipeline,until

class HistoryEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.source=self.root/"scene.mp4";self.source.write_bytes(b"video")
        self.pipe=FakePipeline();self.store=SessionStore(self.root/"sessions",self.pipe)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(lambda:self.store.close())

    def payload(self,text=True):
        return dict(client="lab",mode="playback",source=dict(kind="file",path=str(self.source)),
            profile=dict(id='ru-single-voice-react',version='5'),range=dict(from_s=10,to_s=14),
            recording=dict(save_text=text))

    def ready(self,sid):
        return until(lambda:self.store.snapshot(sid) if self.store.snapshot(sid)["state"]!="processing" else None)

    def created(self,text=True):
        try:
            sid=self.store.create(self.payload(text))["session_id"]
        except APIError as e:
            self.fail("Engine must accept the supported recording policy: "+str(e))
        self.assertEqual(self.ready(sid)["state"],"ready")
        return sid

    def restart(self):
        self.store.close()
        self.pipe=FakePipeline()
        self.pipe.recognize=lambda *a: (_ for _ in ()).throw(AssertionError("History cannot invoke ASR"))
        self.store=SessionStore(self.root/"sessions",self.pipe)

    def test_scene_is_readable_after_restart_without_original_file(self):
        sid=self.created()
        self.store.process(sid,dict(stage="translation"));self.ready(sid)
        self.store.cancel(sid)
        self.source.unlink();self.restart()
        self.assertIn(sid,[r["session_id"] for r in self.store.sessions()["items"]])
        view=self.store.snapshot(sid)
        self.assertTrue(view["historical"]);self.assertTrue(view["read_only"])
        self.assertEqual(view["utterances"][0]["translation_ru"],"Русский перевод")
        self.assertIsNone(self.store.current)
        with self.assertRaises(APIError) as err:self.store.process(sid,dict(stage="translation"))
        self.assertEqual(err.exception.code,"historical_read_only")
        with self.assertRaises(APIError):self.store.playback(sid,dict(command_seq=1,paused=True))

    def test_default_recording_removes_text_from_all_result_files(self):
        payload=self.payload(False);payload.pop("recording")
        sid=self.store.create(payload)["session_id"];self.ready(sid)
        self.store.process(sid,dict(stage="translation"));self.ready(sid)
        self.store.cancel(sid);self.store.close()
        content=b"".join(p.read_bytes() for p in self.root.rglob("*") if p.is_file() and p!=self.source)
        for raw in ("A real phrase.","Русский перевод"):
            self.assertNotIn(raw.encode("utf-8"),content)
        self.restart()
        row=self.store.snapshot(sid)["utterances"][0]
        self.assertIsNone(row["original_text"]);self.assertIsNone(row["translation_ru"])

    def test_no_raw_exception_text_in_recording_disabled_files(self):
        sid=self.created(False)
        def failing(*args):raise ValueError("PRIVATE-REQUEST-TEXT")
        self.pipe.translate=failing
        self.store.process(sid,dict(stage="translation"));self.assertEqual(self.ready(sid)["state"],"failed")
        self.store.cancel(sid);self.store.close()
        content=b"".join(p.read_bytes() for p in self.root.rglob("*") if p.is_file() and p!=self.source)
        self.assertNotIn(b"PRIVATE-REQUEST-TEXT",content)

    def test_repeat_translation_is_another_version_in_another_generation(self):
        sid=self.created()
        self.store.process(sid,dict(stage="translation"));self.ready(sid)
        self.store.process(sid,dict(stage="mix"));self.ready(sid)
        original=self.store.snapshot(sid,generation=1)
        old=original["utterances"][0]["revision_id"]
        self.store.process(sid,dict(stage="translation"));self.ready(sid)
        self.assertEqual(self.store.snapshot(sid)["generation"],2)
        self.store.cancel(sid);self.restart()
        self.assertEqual(len(self.store.snapshot(sid)["generations"]),2)
        row=self.store.utterance(sid,"u1",generation=1,revision_id=old)
        self.assertEqual(row["utterance_id"],"u1")
        self.assertEqual(self.store.snapshot(sid,generation=2)["utterances"][0]["origin_generation"],1)

    def test_failed_history_write_does_not_cancel_the_stage(self):
        sid=self.created()
        with patch.object(self.store.history,"record",side_effect=sqlite3.OperationalError("full")):
            self.store.process(sid,dict(stage="translation"))
            state=self.ready(sid)
        self.assertEqual(state["state"],"ready")
        self.assertIn(state["history"]["status"],("partial","unavailable"))
        self.assertEqual(state["utterances"][0]["translation_ru"],"Русский перевод")

    def test_history_failure_before_start_does_not_enqueue_inference(self):
        with patch.object(self.store.history,"begin",side_effect=sqlite3.OperationalError("full")):
            with self.assertRaises(APIError) as error:self.store.create(self.payload())
        self.assertEqual(error.exception.status,503)
        self.assertFalse(self.pipe.entered.is_set())

    def test_unsupported_recording_is_rejected_before_models(self):
        for extra in (dict(save_inputs=True,save_text=False),dict(save_stage_audio=["invalid_stage"]),dict(save_text="yes")):
            payload=self.payload();payload["recording"]=extra
            with self.assertRaises((APIError,ValueError)):self.store.create(payload)
        self.assertFalse(self.pipe.entered.is_set())

    def test_continuous_generations_survive_revocation_and_pruning(self):
        self.store.close();pipeline=StreamPipeline();pipeline.duration=50
        from engine.audio_translation.sessions import SessionStore as SessionStore
        self.store=SessionStore(self.root/"sessions",pipeline)
        payload=self.payload()
        payload['profile']=dict(id='ru-single-voice-react',version='5')
        payload.pop("range");payload["playback"]=dict(position_s=0,paused=True,rate=1)
        sid=self.store.create(payload)["session_id"]
        until(lambda:self.store.snapshot(sid).get("ready_until_s",0)>=24)
        self.store.playback(sid,dict(command_seq=1,action="select_audio_stream",audio_stream_index=3,position_s=25))
        until(lambda:self.store.snapshot(sid).get("ready_until_s",0)>=49)
        self.store.cancel(sid);self.restart()
        a=self.store.snapshot(sid,generation=1);b=self.store.snapshot(sid,generation=2)
        self.assertEqual(a["audio_stream_index"],1);self.assertEqual(b["audio_stream_index"],3)
        self.assertTrue(all(r["generation"]==1 for r in a["utterances"]))
        self.assertTrue(all(r["generation"]==2 for r in b["utterances"]))

    def test_failed_session_remains_findable_after_close(self):
        sid=self.created()
        self.pipe.translation_error=True
        self.store.process(sid,dict(stage="translation"))
        self.assertEqual(self.ready(sid)["state"],"failed")
        self.store.cancel(sid);self.restart()
        result=self.store.sessions({"state":"failed"})
        self.assertEqual([r["session_id"] for r in result["items"]],[sid])
        self.assertEqual(self.store.snapshot(sid)["state"],"failed")

    def test_disk_recovers_before_close_but_archive_stays_partial(self):
        sid=self.created()
        with patch.object(self.store.history,"record",side_effect=sqlite3.OperationalError("full")),patch.object(self.store.history,"mark_partial",side_effect=sqlite3.OperationalError("full")):
            self.store.process(sid,dict(stage="translation"));self.ready(sid)
        self.store.cancel(sid);self.restart()
        self.assertEqual(self.store.snapshot(sid)["history"]["status"],"partial")
        self.assertEqual(self.store.sessions()["items"][0]["history_status"],"partial")

    def test_repeat_translation_retires_the_last_ready_mix_snapshot(self):
        sid=self.created()
        self.store.process(sid,dict(stage="translation"));self.ready(sid)
        self.store.process(sid,dict(stage="mix"));self.ready(sid)
        before=self.store.snapshot(sid,generation=1)
        self.store.process(sid,dict(stage="translation"));self.ready(sid)
        after=self.store.snapshot(sid,generation=1)
        self.assertEqual((after["state"],after["stage"]),("ready","mix"))
        self.assertEqual(after["utterances"][0]["revision_id"],before["utterances"][0]["revision_id"])
        self.store.cancel(sid);self.restart()
        saved=self.store.snapshot(sid,generation=1)
        self.assertEqual((saved["state"],saved["stage"]),("ready","mix"))
        self.assertEqual(self.store.snapshot(sid,generation=2)["utterances"][0]["origin_generation"],1)

    def test_delete_requires_auth_and_invalidates_only_closed_live_cache(self):
        sid=self.created()
        self.store.keys["old-key"]=(sid,"fingerprint")
        active=self.created()
        server=create_server(self.store,"TOKEN")
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        path=f"http://127.0.0.1:{server.server_port}/api/v1/history/delete"
        def post(data,token="TOKEN"):
            req=urllib.request.Request(path,data=json.dumps(data).encode(),
                headers={"X-Kadr-Token":token,"Content-Type":"application/json"})
            with urllib.request.urlopen(req,timeout=4) as response:return json.load(response)
        request=dict(session_ids=[sid,active])
        for body,token,status in [(request,"BAD",403),({"all_closed":True},"TOKEN",422)]:
            with self.assertRaises(urllib.error.HTTPError) as failure:post(body,token)
            self.assertEqual(failure.exception.code,status)
            failure.exception.close()
        self.assertEqual(post(request),dict(deleted=[sid],cleanup_pending=0))
        self.assertNotIn("old-key",self.store.keys)
        self.assertEqual(self.store.current,active)
        self.assertEqual(self.store.snapshot(active)["state"],"ready")
        with self.assertRaises(APIError):self.store.snapshot(sid)
        self.restart()
        with self.assertRaises(APIError):self.store.snapshot(sid)

    def test_http_list_and_read_have_real_auth_and_reject_bad_selectors(self):
        sid=self.created();self.store.cancel(sid);self.restart()
        server=create_server(self.store,"TOKEN")
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        base="http://127.0.0.1:"+str(server.server_port)
        def get(path,token="TOKEN"):
            with urllib.request.urlopen(urllib.request.Request(base+path,headers={"X-Kadr-Token":token}),timeout=4) as r:return json.load(r)
        self.assertEqual(get("/api/v1/sessions?limit=1")["items"][0]["session_id"],sid)
        self.assertEqual(get("/api/v1/sessions?source_label=scene.mp4")["items"][0]["session_id"],sid)
        self.assertEqual(get("/api/v1/sessions?source_label=scene%25")["items"],[])
        self.assertEqual(get("/api/v1/sessions?source_label=other.mp4")["items"],[])
        self.assertEqual(get("/api/v1/sessions/"+sid+"/diagnostics")["groups"],[])
        with self.assertRaises(urllib.error.HTTPError) as denied:
            get("/api/v1/sessions/"+sid+"/diagnostics","WRONG")
        self.assertEqual(denied.exception.code,403)
        denied.exception.close()
        self.assertTrue(get("/api/v1/sessions/"+sid+"?generation=1")["read_only"])
        for suffix in ("?generation=0","?generation=no","?unknown=x"):
            with self.assertRaises(urllib.error.HTTPError) as e:get("/api/v1/sessions/"+sid+suffix)
            self.assertEqual(e.exception.code,422);e.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as e:get("/api/v1/sessions","WRONG")
        self.assertEqual(e.exception.code,403);e.exception.close()

if __name__=="__main__":unittest.main()
