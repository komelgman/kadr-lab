import json,tempfile,threading,unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from engine.audio_translation.sessions import SessionStore
from engine.server import create_server
from engine.context.subtitles.catalogs import Catalogs,SubtitleError
import test_subtitle_catalogs as fixtures

class NoInference:
    def close(self):pass

class SubtitleAPITests(unittest.TestCase):
    def test_search_cannot_grant_itself_permission(self):
        self.store.subtitles.catalogs=Catalogs(request=self.fixture.request)
        for extra,status in (({},403),({'allowed_subtitle_catalogs':['gestdown']},422)):
            with self.assertRaises(HTTPError) as error:self.call('search',{**self.fixture.payload(),**extra})
            with error.exception as response:self.assertEqual(response.code,status)
        self.assertFalse(self.fixture.calls)
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.video=self.root/'video.mp4';self.video.write_bytes(b'video')
        self.store=SessionStore(self.root/'sessions',NoInference());self.addCleanup(self.store.close)
        self.fixture=fixtures.CatalogTests();self.fixture.setUp()
        self.store.subtitles.catalogs=Catalogs(allowed=['gestdown','opensubtitles'],request=self.fixture.request)
        self.server=create_server(self.store,'token');self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.url='http://127.0.0.1:'+str(self.server.server_port)

    def call(self,path,body=None,token='token'):
        req=Request(self.url+'/api/v1/subtitles/'+path,data=None if body is None else json.dumps(body).encode(),
            headers={'X-Kadr-Token':token,'Content-Type':'application/json'})
        with urlopen(req,timeout=3) as response:return response.status,json.load(response)

    def test_search_prepare_and_binding_without_loading_models(self):
        status,providers=self.call('catalogs');self.assertEqual(status,200);self.assertEqual(providers['items'][0]['id'],'gestdown')
        status,result=self.call('search',self.fixture.payload());self.assertEqual(status,200)
        status,prepared=self.call('prepare',dict(video_path=str(self.video),source=dict(kind='catalog',candidate_id=result['items'][0]['candidate_id']),confirmed=True))
        self.assertEqual(status,201);self.assertEqual(prepared['cue_count'],1)
        self.assertFalse(self.store.jobs);self.assertEqual(prepared['provider'],'gestdown')

    def test_authentication_invalid_input_and_rate_limit_have_distinct_errors(self):
        for path,body,token,status in [('catalogs',None,'wrong',403),('search',{},'token',422)]:
            with self.subTest(path=path),self.assertRaises(HTTPError) as error:self.call(path,body,token)
            self.assertEqual(error.exception.code,status);error.exception.close()
        def fail(*_a,**_k):raise SubtitleError('Лимит каталога.',429,'catalog_rate_limit')
        self.store.subtitles.catalogs=Catalogs(allowed=['gestdown','opensubtitles'],request=fail)
        with self.assertRaises(HTTPError) as error:self.call('search',self.fixture.payload())
        self.assertEqual(error.exception.code,429)
        with error.exception as response:self.assertEqual(json.load(response)['error']['code'],'catalog_rate_limit')

if __name__=='__main__':unittest.main()
