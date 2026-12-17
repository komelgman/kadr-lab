"""Real UI/API acceptance; model inference and the external catalog are deterministic."""
import argparse,json,os,sys,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine.audio_translation.sessions import SessionStore
from engine.server import create_server as engine_server
from engine.context.subtitles.catalogs import Catalogs
from engine.context.subtitles.context import context_for
from lab.application import Application
from lab.server import create_server as lab_server
import lab.features.subtitles.service as selection
from test_processing import FakePipeline
from test_subtitle_catalogs import CatalogTests

class Pipeline(FakePipeline):
    def translate(self,job,report,check):
        result=super().translate(job,report,check)
        hints=context_for(job,job['range']['from_s'],job['range']['to_s'],'en')
        for row in result['utterances']:row['subtitle_context']=dict(hints,provided=len(hints['cues']))
        return result

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--data-dir',type=Path,required=True)
    args=parser.parse_args();args.data_dir.mkdir(parents=True,exist_ok=True)
    text=args.data_dir/'one.en.srt';text.write_text('1\n00:00:00,200 --> 00:00:01,200\nLocal fixture clue.\n',encoding='utf-8')
    selection.select_file=lambda *_:str(text)
    fixture=CatalogTests();fixture.setUp()
    def request(url,**kwargs):
        return b'{"shows":[]}' if '/shows/search/Missing' in url else fixture.request(url,**kwargs)
    store=SessionStore(args.data_dir/'engine/sessions',Pipeline());store.subtitles.catalogs=Catalogs(allowed=['gestdown','opensubtitles'] if os.getenv('CHECK_CATALOG_SWITCH') else ['gestdown'],api_key='test',request=request)
    engine=engine_server(store,'subtitle-fixture');threading.Thread(target=engine.serve_forever,daemon=True).start()
    app=Application(args.data_dir/'lab');app.engine.connection=dict(url='http://127.0.0.1:'+str(engine.server_port),token='subtitle-fixture')
    server=lab_server(app);threading.Thread(target=server.serve_forever,daemon=True).start()
    print(json.dumps(dict(url='http://127.0.0.1:'+str(server.server_port)+'/#token='+app.token)),flush=True)
    try:sys.stdin.readline()
    finally:
        server.shutdown();server.server_close();app.playback.stop();engine.shutdown();engine.server_close();store.close()

if __name__=='__main__':main()
