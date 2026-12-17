"""Real HTTP wait/revocation/disconnect behavior including the lab relay."""
import http.client
from pathlib import Path
import tempfile,threading,time,unittest
from urllib.parse import urlsplit
from lab.application import Application
from lab.server import create_server as lab_server
from engine.audio_translation.sessions import SessionStore
from engine.server import create_server
from test_streaming import StreamPipeline,until
class StreamHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.source=self.root/'source.mp4';self.source.write_bytes(b'video')
        self.pipeline=StreamPipeline();self.pipeline.gate.clear();self.store=SessionStore(self.root/'jobs',self.pipeline)
        state=self.store.create(dict(client='lab',mode='playback',profile=dict(id='ru-single-voice-react',version='5'),source=dict(kind='file',path=str(self.source))))
        self.sid=state['session_id'];self.url=state['audio_url'];self.reading=0
        audio=self.store.jobs[self.sid]['audio'];read=audio.read
        def observed(*args,**kwargs):
            self.reading+=1
            try:return read(*args,**kwargs)
            finally:self.reading-=1
        audio.read=observed
        self.service=create_server(self.store,'token');threading.Thread(target=self.service.serve_forever,daemon=True).start()
        self.app=Application(self.root/'app');self.app.engine.connection=dict(url=f'http://127.0.0.1:{self.service.server_port}',token='token')
        self.lab=lab_server(self.app);threading.Thread(target=self.lab.serve_forever,daemon=True).start()
    def tearDown(self):
        self.pipeline.gate.set();self.store.close();self.lab.shutdown();self.lab.server_close();self.service.shutdown();self.service.server_close();self.temp.cleanup()
    def request(self,relay=False):
        client=http.client.HTTPConnection('127.0.0.1',self.lab.server_port if relay else self.service.server_port,timeout=2)
        client.request('GET',('/engine' if relay else '')+self.url,headers={'Range':'bytes=44-59'})
        response=client.getresponse();self.assertEqual(response.status,206);return client,response
    def test_disconnected_direct_reader_does_not_wait_for_preparation(self):self.disconnect(False)
    def test_disconnected_relay_reader_does_not_wait_for_preparation(self):self.disconnect(True)
    def disconnect(self,relay):
        client,response=self.request(relay);until(lambda:self.reading==1)
        response.close();client.close()
        until(lambda:self.reading==0,timeout=1)
    def test_generation_change_ends_inflight_response(self):
        client,response=self.request();until(lambda:self.reading==1)
        self.store.playback(self.sid,dict(command_seq=1,action='seek',position_s=300))
        with self.assertRaises(http.client.IncompleteRead):response.read()
        response.close();client.close();until(lambda:self.reading==0)
if __name__=='__main__':unittest.main()
