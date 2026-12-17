"""Windows MPV + laboratory + HTTP engine. Local range fixture. Real models only with --installed."""
import argparse
import json
import subprocess
import tempfile
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from imageio_ffmpeg import get_ffmpeg_exe
from engine.audio_translation.sessions import SessionStore
from engine.pipeline import LocalPipeline
from engine.server import create_server
from lab.adapters.engine import EngineClient
from lab.features.playback.sources import TorrServer
from lab.features.playback.service import PlaybackSession
from lab.features.processing.service import Processing
from tests.test_streaming import StreamPipeline, until
from tests.test_torrserver_stream import RangeServer


def build_test_engine(stack,root):
    path=root/'fixture.mkv'
    subprocess.run([get_ffmpeg_exe(),'-nostdin','-v','error','-f','lavfi','-i',
                    'color=size=160x90:rate=10:duration=60','-f','lavfi','-i',
                    'sine=frequency=440:duration=60:sample_rate=44100','-ac','2',
                    '-c:v','mpeg4','-c:a','pcm_s16le',str(path)],check=True,timeout=15)
    probe=LocalPipeline('.')
    stack.callback(probe.close)
    pipeline=StreamPipeline()
    pipeline.describe=probe.describe
    pipeline.gate.clear()
    store=SessionStore(root/'sessions',pipeline)
    stack.callback(store.close)
    server=create_server(store,'fixture')
    stack.callback(server.server_close)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    stack.callback(server.shutdown)
    engine=EngineClient(root,root)
    engine.connection=dict(url=f'http://127.0.0.1:{server.server_port}',token='fixture')
    engine.ensure=lambda:None
    return engine,pipeline,store,path


def verify(mpv,installed=None,output=None,dataset=None,clip='garden-en'):
    with ExitStack() as stack:
        if installed:
            from evals.media import playback_variant
            if not dataset:raise ValueError('--installed requires --dataset.')
            if not output or output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
                raise ValueError('Use a private output directory outside the project.')
            variant=playback_variant(dataset,clip)
            if variant['duration_s']<=250:raise ValueError('The seek check requires a clip longer than 250 s.')
            output.mkdir(parents=True,exist_ok=False)
            engine=EngineClient(output,installed)
            stack.callback(engine.close)
            path=Path(variant['path'])
            pipeline=store=None
        else:
            root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            engine,pipeline,store,path=build_test_engine(stack,root)
        fixture=RangeServer(path)
        stack.callback(fixture.close)
        config=dict(mpv_path=mpv,torrserver_url=fixture.source['server'],username='a',password='b')
        playback=PlaybackSession(SimpleNamespace(read=lambda:dict(config)),engine)
        processing=Processing(playback,engine)
        spawn=subprocess.Popen
        def headless(command,*args,**kwargs):
            if Path(command[0]).name.lower()=='mpv.exe':
                command=[v for v in command if not v.startswith('--force-window=')]
                command+=['--force-window=no','--vo=null','--ao=null']
            return spawn(command,*args,**kwargs)
        files=[dict(index=1,name='other.mkv',size=1),
               dict(index=3,name=path.name,size=path.stat().st_size)]
        stack.enter_context(patch.object(TorrServer,'resolve',return_value=('b'*40,files)))
        stack.enter_context(patch('lab.features.playback.players.subprocess.Popen',headless))
        stack.callback(playback.stop)
        def view():
            return playback.state()['playback']
        def wait(condition,timeout=8):
            try:until(lambda:condition(view()),timeout=timeout)
            except AssertionError:
                print({k:view().get(k) for k in ('stage','message','dub_mode','dub_waiting','dub_message','paused','position','rate')})
                raise
        job=playback.start('torrent','magnet:?xt=urn:btih:'+'b'*40,'mpv','tab')['playback']['id']
        wait(lambda v:v['stage']=='choosing')
        playback.choose(job,3)
        wait(lambda v:v['stage']=='playing' and v.get('position',0)>.1)
        def action(name='playback',**kwargs):
            return processing.watch_action('watch/'+name,dict(job=job,owner='tab',**kwargs))
        options={}
        if installed:
            player=playback.job['player']
            player.command(['set_property','pause',True])
            player.command(['seek',126.,'absolute+exact'])
            wait(lambda v:v.get('paused') and abs(v['position']-126)<.15)
            options=dict(profile=dict(id='ru-single-voice-react',version='5'),
                         recording=dict(save_text=True,save_inputs=True))
        started=time.monotonic()
        result=action('start',playback=dict(position_s=view()['position'],rate=1.,paused=False),**options)
        sid=result['session_id']
        wait(lambda v:v.get('dub_waiting') and v.get('paused'))
        if pipeline:pipeline.gate.set()
        def translated(v):
            return v.get('dub_mode')=='mix' and not v.get('dub_waiting') and not v.get('paused') and any(
                t.get('external') and t.get('id')==v.get('selected_audio') for t in v['audio_tracks'])
        wait(translated,180 if installed else 8)
        first=round(time.monotonic()-started,3)
        if installed:
            wait(lambda v:translated(v) and v['position']>128,15)
            assert engine.state()['ready_until_s']<248
            print(json.dumps(dict(first_play_s=first,original_position=view()['position'])),flush=True)
        action(playback=dict(paused=True,rate=1.5))
        wait(lambda v:v.get('paused') and v.get('rate')==1.5)
        action('mode',mode='original')
        wait(lambda v:v.get('dub_mode')=='original' and not any(t.get('external') for t in v['audio_tracks']))
        action('mode',mode='mix')
        if pipeline:pipeline.gate.clear()
        target=248. if installed else 43.
        started=time.monotonic()
        seek=action(playback=dict(action='seek',position_s=target,paused=False,rate=1.))
        wait(lambda v:v['position']>=target-.15 and v.get('dub_waiting') and v.get('paused'))
        if pipeline:pipeline.gate.set()
        wait(translated,90 if installed else 8)
        resumed=round(time.monotonic()-started,3)
        wait(lambda v:translated(v) and v['position']>target+(2. if installed else .3),15)
        assert engine.state()['generation']==seek['generation']==result['generation']+1
        playback.stop(job)
        wait(lambda v:v['stage']=='cancelled')
        status=store.snapshot(sid) if store else engine.request('GET','/api/v1/sessions/'+sid)
        assert status['state']=='cancelled'
        print(json.dumps(dict(mpv=True,waiting=True,pause=True,rate=1.5,original=True,
                              seek=target,generation=seek['generation'],cancelled=True,
                              first_play_s=first,seek_play_s=resumed,models=bool(installed))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mpv',required=True)
    parser.add_argument('--installed',type=Path,help='Run V5 from this installation with real GPU models.')
    parser.add_argument('--output',type=Path,help='New private directory for engine history with --installed.')
    parser.add_argument('--dataset',type=Path,help='Directory containing manifest.json. Required with --installed.')
    parser.add_argument('--clip',help='Clip ID for --installed (default: garden-en).')
    args=parser.parse_args()
    if args.installed and not args.dataset:parser.error('--installed requires --dataset.')
    if not args.installed and (args.dataset or args.clip):parser.error('--dataset and --clip require --installed.')
    args.clip=args.clip or 'garden-en'
    verify(**vars(args))
