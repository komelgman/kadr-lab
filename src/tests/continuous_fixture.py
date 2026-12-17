"""Real HTTP lab/engine wiring with deterministic inference and a gated second part."""
import json,sys,threading,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from lab.application import Application
from lab.server import create_server
from engine.audio_translation.sessions import SessionStore
from engine.server import create_server as engine_server
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_streaming import StreamPipeline
class Pipeline(StreamPipeline):
    def __init__(self):super().__init__();self.duration=302.48;self.first=True
    def prepare_chunk(self,job,start,end,report,check):
        result=super().prepare_chunk(job,start,min(end,start+2),report,check)
        if self.first:self.first=False;self.gate.clear()
        return result

# A spawned media worker imports this module on Windows. Only the parent serves HTTP.
if __name__ == "__main__":
    root=Path(sys.argv[1]);root.mkdir(parents=True,exist_ok=True)
    pipeline=Pipeline()
    if os.environ.get('ORIGINAL_FIXTURE'):
        from engine.pipeline import LocalPipeline
        adapter=LocalPipeline(Path(__file__).resolve().parents[2])
        pipeline.describe=adapter.describe
        pipeline.source_audio=adapter.source_audio
    store=SessionStore(root/'engine-sessions',pipeline)
    restart=store.continuous.restart
    def traced_restart(job,reason="opened"):
        restart(job,reason=reason)
        audio=job['audio'];read=audio.read
        def traced_read(offset,count,**kwargs):
            with (root/'audio-reads.log').open('a',encoding='utf-8') as log:log.write(f'{offset} {count} ready={audio.ready_frames} total={audio.frames}\n')
            return read(offset,count,**kwargs)
        audio.read=traced_read
    store.continuous.restart=traced_restart
    service=engine_server(store,'fixture-engine-token');threading.Thread(target=service.serve_forever,daemon=True).start()
    app=Application(root)
    app.engine.connection=dict(url=f'http://127.0.0.1:{service.server_port}',token='fixture-engine-token')
    dispatch=app.dispatch
    def commands(action,args):
        if action=='fixture/release':pipeline.gate.set();return dict(ok=True)
        return dispatch(action,args)
    app.dispatch=commands
    server=create_server(app)
    if os.environ.get("TRACE_THREADS"):
        import faulthandler
        faulthandler.dump_traceback_later(5)
    (root/'session.json').write_text(json.dumps(dict(url=f'http://127.0.0.1:{server.server_port}',token=app.token)),encoding='utf-8')
    try:server.serve_forever(poll_interval=.1)
    finally:
        pipeline.gate.set();app.stop();app.engine.close();store.close();service.shutdown();service.server_close();server.server_close()
