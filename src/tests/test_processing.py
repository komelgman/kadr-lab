"""Contract and lifecycle tests; expensive GPU adapter is the only fake."""
import json
import math
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from engine.audio_translation.sessions import SessionStore, APIError
from engine.server import create_server
from lab.adapters.engine import EngineClient
from unittest.mock import patch


class FakePipeline:
    def __init__(self):
        self.gate = threading.Event()
        self.gate.set()
        self.entered = threading.Event()

    def recognize(self, job, report, check):
        self.entered.set()
        while not self.gate.wait(.01):
            check()
        check()
        return dict(language="en", utterances=[
            dict(utterance_id="u1", start_s=job["range"]["from_s"]+.2,
                 end_s=job["range"]["from_s"]+1.2, original_text="A real phrase.",
                 verified_text=None, translation_ru=None, status="recognized", clips=[])],
            artifacts=[])

    def translate(self, job, report, check):
        while not self.gate.wait(.01): check()
        check()
        if getattr(self,"translation_error",False): raise ValueError("Translation failed")
        rows=json.loads(json.dumps(job["view"]["utterances"]))
        for row in rows:
            row.update(verified_text=row["original_text"],translation_ru="Русский перевод",
                       translation_check=dict(status="accepted",method="eo"),status="translated")
        if getattr(self,"bad_identity",False): rows[0]["utterance_id"]="someone-else"
        return dict(utterances=rows,artifacts=[])


    def synthesize(self, job, utterance_id, report, check):
        if getattr(self,"synthesis_error",False): raise ValueError("Synthesis failed")
        check()
        rows=json.loads(json.dumps(job["view"]["utterances"]))
        row=next(r for r in rows if r["utterance_id"]==utterance_id)
        path=job["directory"]/(utterance_id+"-tts.wav")
        import wave,struct
        with wave.open(str(path),"wb") as stream:
            stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(16000)
            stream.writeframes(b"".join(struct.pack("<h",int(5000*math.sin(i*.15))) for i in range(16000)))
        row.update(status="synthesized",synthesis=dict(voice_id="voxcpm-neutral",duration_s=1))
        return dict(utterances=rows,artifacts=[dict(stage="tts_before_fit",utterance_id=utterance_id,
                    path=str(path),duration_s=1,offset_s=row["start_s"])])


    def mix(self, job, report, check):
        check()
        rows=json.loads(json.dumps(job["view"]["utterances"]))
        path=job["directory"]/"mix.wav"
        import wave,struct
        frames=round((job["range"]["to_s"]-job["range"]["from_s"])*16000)
        with wave.open(str(path),"wb") as stream:
            stream.setnchannels(2);stream.setsampwidth(2);stream.setframerate(16000)
            stream.writeframes(b"".join(struct.pack("<hh",int(3000*math.sin(i*.15)),int(3000*math.sin(i*.15))) for i in range(frames)))
        for row in rows: row["status"]="mixed"
        return dict(utterances=rows,ready_until_s=job["range"]["to_s"],artifacts=[
            dict(stage="mix",path=str(path),duration_s=frames/16000,offset_s=job["range"]["from_s"])])


class ProcessingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.source = self.root/"sample.mp4"
        self.source.write_bytes(b"fixture-video")
        self.pipeline = FakePipeline()
        self.store = SessionStore(self.root/"jobs", self.pipeline)

    def tearDown(self):
        self.pipeline.gate.set()
        self.store.close()
        self.directory.cleanup()

    def request(self, start=10, end=14):
        return dict(client="lab", mode="playback",
                    source=dict(kind="file", path=str(self.source)),
                    profile=dict(id='ru-single-voice-react',version='5'),
                    range=dict(from_s=start, to_s=end))

    def finished(self, session_id):
        for _ in range(300):
            state = self.store.snapshot(session_id)
            if state["state"] != "processing":
                return state
            time.sleep(.01)
        self.fail("Processing did not finish")

    def test_v5_profile_is_frozen_in_live_state_and_history_configuration(self):
        payload=self.request()
        sid=self.store.create(payload)['session_id'];self.finished(sid)
        payload['profile']['id']='ru-single-voice'
        self.assertEqual(self.store.snapshot(sid)['profile'],dict(id='ru-single-voice-react',version='5'))
        snapshot=self.store.snapshot(sid,generation=1)['profile_snapshot']['config']
        self.assertEqual(snapshot['policy'],'react_v5');self.assertNotIn('sgr',snapshot)
        self.assertFalse(snapshot['orchestration']['external_tracing'])

    def test_scene_mix_has_exact_scope_duration_and_audio_reference(self):
        session=self.translated()
        self.store.process(session,dict(stage="mix"))
        state=self.finished(session)
        self.assertEqual(state["state"],"ready")
        self.assertEqual(state["ready_until_s"],14)
        self.assertEqual(state["outputs"]["mix"]["duration_s"],4)
        self.assertEqual(state["outputs"]["mix"]["offset_s"],10)
        self.assertIn("/audio/1?",state["audio_url"])

    def test_new_translation_retires_previous_audio_generation(self):
        session=self.translated()
        self.store.process(session,dict(stage="mix"));before=self.finished(session)
        self.store.process(session,dict(stage="translation"));self.finished(session)
        self.store.process(session,dict(stage="mix"));after=self.finished(session)
        self.assertGreater(after["generation"],before["generation"])
        from urllib.parse import urlsplit,parse_qs
        key=parse_qs(urlsplit(before["audio_url"]).query)["key"][0]
        with self.assertRaises(APIError) as error:self.store.audio(session,key,before["generation"])
        self.assertEqual(error.exception.status,410)

    def test_mix_requires_previous_translation(self):
        session=self.store.create(self.request())["session_id"]
        self.finished(session)
        with self.assertRaises(APIError):self.store.process(session,dict(stage="mix"))

    def translated(self):
        session=self.store.create(self.request())["session_id"]
        self.finished(session)
        self.store.process(session,dict(stage="translation"))
        self.finished(session)
        return session

    def test_synthesize_selected_utterance(self):
        session=self.translated()
        self.store.process(session,dict(stage="synthesis",utterance_id="u1"))
        state=self.finished(session)
        self.assertEqual(state["state"],"ready")
        row=state["utterances"][0]
        self.assertEqual(row["translation_ru"],"Русский перевод")
        self.assertTrue(any(c["stage"]=="tts_before_fit" for c in row["clips"]))

    def test_synthesis_requires_translation_and_known_id(self):
        session=self.store.create(self.request())["session_id"]
        self.finished(session)
        with self.assertRaises(APIError):
            self.store.process(session,dict(stage="synthesis",utterance_id="u1"))
        self.store.process(session,dict(stage="translation"));self.finished(session)
        with self.assertRaises(APIError):
            self.store.process(session,dict(stage="synthesis",utterance_id="missing"))

    def test_failed_synthesis_keeps_source_and_translation(self):
        session=self.translated()
        self.pipeline.synthesis_error=True
        self.store.process(session,dict(stage="synthesis",utterance_id="u1"))
        state=self.finished(session)
        self.assertEqual(state["state"],"failed")
        self.assertEqual(state["utterances"][0]["translation_ru"],"Русский перевод")

    def test_new_translation_revokes_old_synthesis(self):
        session=self.translated()
        self.store.process(session,dict(stage="synthesis",utterance_id="u1"))
        row=self.finished(session)["utterances"][0]
        clip=next(c for c in row["clips"] if c["stage"]=="tts_before_fit")
        from urllib.parse import urlsplit,parse_qs
        query=parse_qs(urlsplit(clip["url"]).query)
        self.store.process(session,dict(stage="translation"));state=self.finished(session)
        self.assertFalse(any(c["stage"]=="tts_before_fit" for c in state["utterances"][0]["clips"]))
        self.assertNotIn("synthesis",state["utterances"][0])
        self.assertNotIn("fit",state["utterances"][0])
        with self.assertRaises(APIError):
            self.store.media(session,query["key"][0],clip["artifact_id"],"tts_before_fit")

    def test_translation_keeps_ids_times_and_original(self):
        session=self.store.create(self.request())["session_id"]
        original=self.finished(session)["utterances"][0]
        self.store.process(session,dict(stage="translation"))
        row=self.finished(session)["utterances"][0]
        for field in ["utterance_id","start_s","end_s","original_text"]:
            self.assertEqual(row[field],original[field])
        self.assertEqual(row["translation_ru"],"Русский перевод")
        self.assertIn("translation",self.store.snapshot(session)["completed_stages"])

    def test_translation_failure_retains_recognized_text(self):
        session=self.store.create(self.request())["session_id"]
        self.finished(session)
        self.pipeline.translation_error=True
        self.store.process(session,dict(stage="translation"))
        state=self.finished(session)
        self.assertEqual(state["state"],"failed")
        self.assertEqual(state["utterances"][0]["original_text"],"A real phrase.")
        self.assertIsNone(state["utterances"][0]["translation_ru"])

    def test_translation_cannot_replace_utterance_identity(self):
        session=self.store.create(self.request())["session_id"]
        self.finished(session)
        self.pipeline.bad_identity=True
        self.store.process(session,dict(stage="translation"))
        state=self.finished(session)
        self.assertEqual(state["state"],"failed")
        self.assertEqual(state["utterances"][0]["utterance_id"],"u1")
        self.assertIsNone(state["utterances"][0]["translation_ru"])

    def test_cannot_translate_during_recognition_or_after_close(self):
        self.pipeline.gate.clear()
        session=self.store.create(self.request())["session_id"]
        self.assertTrue(self.pipeline.entered.wait(2))
        with self.assertRaises(APIError): self.store.process(session,dict(stage="translation"))
        self.store.cancel(session)
        with self.assertRaises(APIError): self.store.process(session,dict(stage="translation"))

    def test_cancel_translation_rejects_late_translation(self):
        session=self.store.create(self.request())["session_id"]
        self.finished(session)
        self.pipeline.gate.clear()
        self.store.process(session,dict(stage="translation"))
        self.store.cancel(session)
        self.pipeline.gate.set()
        time.sleep(.05)
        state=self.store.snapshot(session)
        self.assertEqual(state["state"],"cancelled")
        self.assertIsNone(state["utterances"][0]["translation_ru"])

    def test_real_timebase_and_card(self):
        state = self.store.create(self.request())
        state = self.finished(state["session_id"])
        self.assertEqual(state["state"], "ready")
        row = self.store.utterances(state["session_id"])["items"][0]
        self.assertEqual(row["start_s"], 10.2)
        self.assertEqual(self.store.utterance(state["session_id"], "u1")["original_text"], "A real phrase.")
        self.assertIsNone(row["translation_ru"])

    def test_model_runtime_and_close_stay_on_one_worker_thread(self):
        calls=[]
        original=self.pipeline.recognize
        def recognize(*args):
            calls.append(threading.current_thread())
            return original(*args)
        self.pipeline.recognize=recognize
        self.pipeline.close=lambda:calls.append(threading.current_thread())
        for _ in range(2):
            self.finished(self.store.create(self.request())["session_id"])
        self.store.close()
        self.assertEqual(len(calls),3)
        self.assertTrue(all(thread is calls[0] for thread in calls),
                        "Windows GPU mutex must retain the same owning worker thread")

    def test_invalid_intervals_do_not_launch_processing(self):
        for start, end in [(0,0),(-1,2),(3,2),(0,61),(True,2),(0,float("nan"))]:
            with self.subTest(start=start,end=end), self.assertRaises(APIError):
                self.store.create(self.request(start,end))
        self.assertFalse(self.pipeline.entered.is_set())

    def test_missing_source_and_unsupported_profile(self):
        self.source.unlink()
        with self.assertRaises(APIError): self.store.create(self.request())
        self.source.write_bytes(b"x")
        request=self.request()
        request["profile"]["version"]="unavailable"
        with self.assertRaises(APIError): self.store.create(request)

    def test_unknown_options_rejected(self):
        request=self.request()
        request["experiment"]={"lookahead_s":0}
        with self.assertRaises(APIError): self.store.create(request)

    def test_cancelled_job_never_publishes_late_result(self):
        self.pipeline.gate.clear()
        session=self.store.create(self.request())["session_id"]
        self.assertTrue(self.pipeline.entered.wait(2))
        self.store.cancel(session)
        self.pipeline.gate.set()
        time.sleep(.06)
        state=self.store.snapshot(session)
        self.assertEqual(state["state"], "cancelled")
        self.assertEqual(state["utterances"], [])

    def test_new_session_replaces_old(self):
        self.pipeline.gate.clear()
        old=self.store.create(self.request())["session_id"]
        self.assertTrue(self.pipeline.entered.wait(2))
        new=self.store.create(self.request(20,24))["session_id"]
        self.pipeline.gate.set()
        self.assertEqual(self.finished(new)["utterances"][0]["start_s"],20.2)
        self.assertEqual(self.store.snapshot(old)["state"],"cancelled")

    def test_closed_ready_session_releases_audio_working_buffers(self):
        session=self.store.create(self.request())["session_id"]
        self.finished(session)
        self.store.jobs[session]["context"]["audio_buffer"]=bytearray(32)
        self.store.cancel(session)
        self.assertEqual(self.store.jobs[session]["context"],{})

    def test_expected_view_signature_is_checked_before_processing(self):
        from engine.audio_translation.sessions import signature
        request=self.request()
        request["source"]["expected_signature"]=list(signature(self.source))
        self.source.write_bytes(b"replaced-after-video-open")
        with self.assertRaises(APIError) as error:self.store.create(request)
        self.assertEqual(error.exception.code,"source_changed")
        self.assertFalse(self.pipeline.entered.is_set())

    def test_source_change_rejects_result(self):
        self.pipeline.gate.clear()
        session=self.store.create(self.request())["session_id"]
        self.assertTrue(self.pipeline.entered.wait(2))
        self.source.write_bytes(b"different video")
        self.pipeline.gate.set()
        state=self.finished(session)
        self.assertEqual(state["state"],"failed")
        self.assertEqual(state["utterances"],[])

    def test_idempotency_does_not_duplicate_and_conflict_is_explicit(self):
        a=self.store.create(self.request(),key="request-one")
        b=self.store.create(self.request(),key="request-one")
        self.assertEqual(a["session_id"],b["session_id"])
        with self.assertRaises(APIError) as error:
            self.store.create(self.request(20,24),key="request-one")
        self.assertEqual(error.exception.status,409)


class ProcessingHTTPTests(ProcessingTests):
    def setUp(self):
        super().setUp()
        self.server=create_server(self.store,token="test-token")
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.url=f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        super().tearDown()

    def call(self,path,body=None,token="test-token",origin=None):
        headers={"X-Kadr-Token":token}
        if origin: headers["Origin"]=origin
        data=None
        if body is not None:
            data=json.dumps(body).encode()
            headers["Content-Type"]="application/json"
        req=urllib.request.Request(self.url+path,data=data,headers=headers)
        return urllib.request.urlopen(req,timeout=3)

    def test_only_release_profile_can_resolve_and_open_over_http(self):
        from tests.test_v5_release_profile import RETIRED, V5
        from urllib.error import HTTPError
        with self.call('/api/v1/capabilities') as response:
            self.assertEqual(json.load(response)['profiles'], [V5])
        with self.call('/api/v1/workflows') as response:
            self.assertEqual(set(json.load(response)),{'scene','react_v5'})
        for profile in RETIRED:
            for route, data in [('/api/v1/profiles/resolve',dict(video_signature=[1,2,3,4])),
                                ('/api/v1/sessions',self.request())]:
                with self.subTest(route=route,profile=profile):
                    with self.assertRaises(HTTPError) as caught:
                        self.call(route,dict(data,profile=profile))
                    with caught.exception as response:
                        self.assertEqual(response.code,422)
                        self.assertIn('profile_incompatible',response.read().decode())
        with self.call('/api/v1/profiles/resolve',dict(profile=V5,video_signature=[1,2,3,4])) as response:
            self.assertEqual(json.load(response)['configuration']['policy'],'react_v5')
        with self.call('/api/v1/sessions',self.request()) as response:
            self.assertEqual(json.load(response)['profile'],V5)

    def test_lab_proxy_preserves_unsatisfied_range_header(self):
        from lab import application as lab
        from lab.server import create_server as create_lab_server
        session=self.translated()
        self.store.process(session,dict(stage="synthesis",utterance_id="u1"))
        state=self.finished(session)
        clip=next(c for c in state["utterances"][0]["clips"] if c["stage"]=="tts_before_fit")
        size=self.store.jobs[session]["artifacts"][clip["artifact_id"]]["path"].stat().st_size
        application=lab.Application(self.root/"lab")
        application.engine.connection=dict(url=self.url,token="test-token")
        server=create_lab_server(application)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            for value in ["bytes=99999999-","bytes=not-a-range"]:
                req=urllib.request.Request(f"http://127.0.0.1:{server.server_port}/engine"+clip["url"],headers={"Range":value})
                with self.assertRaises(urllib.error.HTTPError) as error:urllib.request.urlopen(req,timeout=3)
                self.assertEqual(error.exception.code,416)
                self.assertEqual(error.exception.headers.get("Content-Range"),f"bytes */{size}")
                error.exception.close()
        finally:
            server.shutdown();server.server_close();thread.join(2)
            application.engine.connection=None;application.engine.close()

    def test_final_audio_supports_range_generation_and_close(self):
        session=self.translated()
        self.store.process(session,dict(stage="mix"))
        state=self.finished(session)
        with self.call(state["audio_url"],token="") as response:
            self.assertEqual(response.headers["Content-Type"],"audio/wav")
            self.assertEqual(response.read(4),b"RIFF")
        from urllib.parse import urlsplit
        headers={"Range":"bytes=0-43"}
        req=urllib.request.Request(self.url+state["audio_url"],headers=headers)
        with urllib.request.urlopen(req,timeout=3) as response:
            self.assertEqual(response.status,206)
            self.assertEqual(len(response.read()),44)
        self.store.cancel(session)
        with self.assertRaises(urllib.error.HTTPError) as error:self.call(state["audio_url"])
        self.assertEqual(error.exception.code,410);error.exception.close()

    def test_missing_audio_is_not_a_connection_reset(self):
        session=self.translated()
        self.store.process(session,dict(stage="synthesis",utterance_id="u1"))
        state=self.finished(session)
        clip=next(c for c in state["utterances"][0]["clips"] if c["stage"]=="tts_before_fit")
        self.store.jobs[session]["artifacts"][clip["artifact_id"]]["path"].unlink()
        with self.assertRaises(urllib.error.HTTPError) as error:self.call(clip["url"])
        self.assertEqual(error.exception.code,404);error.exception.close()

    def test_lab_client_can_trigger_translation(self):
        session=self.store.create(self.request())["session_id"]
        self.finished(session)
        client=EngineClient(self.root/"client",self.root)
        client.connection=dict(url=self.url,token="test-token")
        client.current=session
        client.source_id="playback-one"
        try:
            result=client.process("translation")
            self.assertEqual(result["stage"],"translation")
            self.assertEqual(self.finished(session)["utterances"][0]["translation_ru"],"Русский перевод")
        finally:
            client.connection=None
            client.close()

    def test_token_and_origin(self):
        for token,origin in [("",None),("wrong",None),("test-token","https://evil.invalid")]:
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.call("/api/v1/capabilities",token=token,origin=origin)
            self.assertEqual(error.exception.code,403)
            error.exception.close()

    def test_open_list_and_read_card_via_http(self):
        with self.call("/api/v1/sessions",self.request()) as response:
            self.assertEqual(response.status,201)
            session=json.load(response)["session_id"]
        self.finished(session)
        with self.call(f"/api/v1/sessions/{session}/utterances") as response:
            row=json.load(response)["items"][0]
        with self.call(f"/api/v1/sessions/{session}/utterances/{row['utterance_id']}") as response:
            self.assertEqual(json.load(response)["start_s"],10.2)

    def test_capability_url_does_not_open_arbitrary_paths(self):
        session=self.store.create(self.request())["session_id"]
        self.finished(session)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.call(f"/api/v1/sessions/{session}/clips/original?artifact_id=../../secret&key=bad")
        self.assertEqual(error.exception.code,403)
        error.exception.close()


class EngineLauncherTests(unittest.TestCase):
    def test_venv_launcher_pid_may_differ_from_service_pid(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            client=EngineClient(root/"data",root)
            class Launcher:
                pid=123
                def poll(self): return None
                def wait(self,timeout=None): return 0
            def start(command,**kwargs):
                self.assertEqual(command[command.index("--subtitle-catalog")+1],"gestdown")
                instance=command[command.index("--instance-id")+1] if "--instance-id" in command else "new-instance"
                (client.directory/"engine-session.json").write_text(json.dumps(dict(
                    pid=456,instance_id=instance,url="http://127.0.0.1:12345",token="test")),encoding="utf-8")
                return Launcher()
            with patch.object(client,"configuration",return_value=dict(python="python",components=str(root),allowed_subtitle_catalogs=["gestdown"])), \
                 patch("lab.adapters.engine.subprocess.Popen",side_effect=start), \
                 patch("lab.adapters.engine.time.sleep"):
                try:
                    client.ensure()
                    self.assertEqual(client.connection["pid"],456)
                finally:
                    client.connection=None
                    client.close()
