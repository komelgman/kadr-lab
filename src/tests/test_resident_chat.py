import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer


class ResidentChatTests(unittest.TestCase):
    def test_v5_recorded_transport_accepts_plain_text_for_reason_and_translation(self):
        from unittest.mock import patch
        from engine.audio_translation.translation import transport,provider
        with patch.object(provider.Translator,'__init__',return_value=None),patch.object(transport,'resident_chat') as call:
            model=transport.make_translator('.',lambda:None)
            model.url='http://127.0.0.1:1'
            model.model_id='test'
            model.check=lambda:None
            model.measurements={'react_v5':{}}
            model.resident_chat('rules','line',{})
            self.assertEqual(call.call_args.args[3],'line')

    def test_cancel_closes_only_request_and_next_request_uses_same_server(self):
        from engine.audio_translation.translation.transport import resident_chat
        seen=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                seen.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                if len(seen)==1:time.sleep(.3)
                body=json.dumps(dict(message=dict(content='{"ok":true}'),prompt_eval_count=2,eval_count=3)).encode()
                try:
                    self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
                except OSError:pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            start=time.monotonic()
            def check():
                if time.monotonic()-start>.1:raise InterruptedError()
            url='http://127.0.0.1:'+str(server.server_port)
            with self.assertRaises(InterruptedError):resident_chat(url,'test','rules',{},dict(type='object'),check)
            self.assertLess(time.monotonic()-start,.25)
            self.assertEqual(resident_chat(url,'test','rules',{},dict(type='object'),lambda:None),{'ok':True})
            self.assertTrue(all(r['keep_alive']==-1 for r in seen))
        finally:server.shutdown();server.server_close();thread.join()
