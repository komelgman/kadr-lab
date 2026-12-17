"""The translation transport and fixed review are independent of model loading."""
from engine.audio_translation.translation.provider import MODEL
import json
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import threading
import time
import unittest

from engine.audio_translation.translation.transport import openai_chat
class ChatTransportTests(unittest.TestCase):
    def test_participant_calls_are_linked_to_targets_in_utterance_history(self):
        from unittest.mock import patch
        from engine.audio_translation.translation.transport import make_translator
        with patch('engine.audio_translation.translation.provider.Translator.__init__',return_value=None),patch('engine.audio_translation.translation.transport.openai_chat',return_value={}) as call:
            translator=make_translator(None,lambda:None);translator.model_id=MODEL;translator.url='http://unused';translator.check=lambda:None
            translator.trace_map={'1':'u1','9':'unrelated'}
            translator._chat('rules',dict(targets=[dict(id=1)],observations=[dict(id=9)]),{})
            self.assertEqual(call.call_args.kwargs['utterance_ids'],['u1'])

    def setUp(self):
        self.seen=threading.Event()
        self.release=threading.Event()
        self.release.set()
        self.received=[]
        self.envelope={"choices":[{"message":{"content":json.dumps({"lines":{"1":"ok"}})}}]}
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                owner.received.append((self.path,json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                owner.seen.set()
                owner.release.wait(3)
                body=json.dumps(owner.envelope).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(body)));self.end_headers()
                try:self.wfile.write(body)
                except OSError:pass
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.server.daemon_threads=True
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.url=f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def test_actual_http_uses_openai_schema_and_parses_choices(self):
        schema={"type":"object"}
        result=openai_chat(self.url,"local-model","rules",{"source":"text"},schema,lambda:None,lambda:None)
        self.assertEqual(result,{"lines":{"1":"ok"}})
        path,body=self.received[0]
        self.assertEqual(path,"/v1/chat/completions")
        self.assertEqual(body["response_format"]["json_schema"]["schema"],schema)
        self.assertFalse(body["stream"])
        self.assertEqual(body.get("reasoning_effort"),"none", "Fixed baseline must match the existing think=False behavior")

    def test_cancellation_aborts_pending_owned_request(self):
        self.release.clear()
        cancelled=threading.Event()
        aborted=threading.Event()
        result=[]
        def check():
            if cancelled.is_set():raise InterruptedError()
        def abort():
            aborted.set();self.release.set()
        def work():
            try:openai_chat(self.url,"local-model","rules",{},{"type":"object"},check,abort)
            except InterruptedError:result.append("cancelled")
        worker=threading.Thread(target=work,daemon=True)
        worker.start()
        self.assertTrue(self.seen.wait(2))
        cancelled.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertTrue(aborted.is_set())
        self.assertEqual(result,["cancelled"])

    def test_malformed_provider_envelope_is_a_safe_value_error(self):
        for value in [[],None,{},dict(choices=[]),dict(choices=[None]),dict(choices=[dict(message=None)]),
                      dict(choices=[dict(message=dict(content=None))]),dict(choices=[dict(message=dict(content='[]'))])]:
            self.envelope=value
            with self.subTest(value=value),self.assertRaises(ValueError):
                openai_chat(self.url,'model','rules',{}, {},lambda:None,lambda:None)
