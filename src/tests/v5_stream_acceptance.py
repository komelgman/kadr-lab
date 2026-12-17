"""Local wall-clock PCM consumer. Set absolute KADR_OLLAMA_DIR and OLLAMA_MODELS paths before running."""
import argparse
import json
from pathlib import Path
from threading import Event
import time
from engine.audio_translation.playback.audio import RATE,FRAME_BYTES
from lab.features.processing.mpv import MPVWatch
from tests.test_mpv_watch import Player


class _StreamClient:
    """Use the same MPV controller with in-process snapshots and PCM reads."""
    connection = {'url': 'http://127.0.0.1'}

    def __init__(self, store, sid, seq):
        self.store, self.sid, self.seq = store, sid, seq
        self.telemetry = []

    def state(self):
        return self.view

    def playback(self, values, source_id=None):
        self.seq += 1
        self.telemetry.append(dict(values))
        return self.store.playback(self.sid, dict(values, command_seq=self.seq))


def consume(store,sid,origin,seconds,seq,start,rate,report,save):
    job=store.jobs[sid];audio=job['audio'];generation=job['view']['generation']
    stop=round(seconds*RATE);played=0;last=start;previous=0;stall=None
    player=Player()
    player.values.update({'time-pos':origin,'duration':origin+seconds,'speed':rate})
    client=_StreamClient(store,sid,seq)
    watch=MPVWatch(player,client,sid,Event(),lambda **values:None,start_thread=False)
    report.update(controller='MPVWatch',telemetry=client.telemetry)
    report.update(generation=generation,origin_s=origin,blocks=[],stalls=[],played_s=0.,nonzero=False)
    while played<stop:
        now=time.monotonic();state=store.snapshot(sid)
        if state['state']=='failed':raise RuntimeError(state['message'])
        if state['generation']!=generation or audio is not job['audio']:raise RuntimeError('Unexpected restart.')
        if now-start>seconds/rate+300:raise TimeoutError('PCM not delivered.')
        ready=audio.ready_frames
        if ready!=previous:
            report['blocks'].append(dict(elapsed_s=round(now-start,3),ready_s=ready/RATE,lead_s=(ready-played)/RATE))
            previous=ready;save()
        was_held=player.values['pause']
        if not was_held:
            need=min(stop-played,round((now-last)*rate*RATE))
            n=min(need,ready-played)
            if n:
                pcm=audio.read(len(audio.header)+played*FRAME_BYTES,n*FRAME_BYTES)
                if len(pcm)!=n*FRAME_BYTES:raise IOError('Incomplete PCM.')
                if not report['nonzero']:report['nonzero']=any(pcm)
                played+=n;report['played_s']=played/RATE;last+=n/(rate*RATE)
        # Bind the original track to the actual file, including non-default streams.
        player.values['track-list'][0]['ff-index']=state.get('audio_stream_index')
        player.values['time-pos']=origin+min(seconds,played/RATE)
        client.view=state
        watch.tick()
        held=player.values['pause']
        if was_held and not held:
            if stall is None:report['first_pcm_s']=round(now-start,3)
            else:report['stalls'].append(dict(at_s=origin+played/RATE,duration_s=round(now-stall,3)))
            last=now
        elif not was_held and held and played<stop:
            stall=now
        time.sleep(.15)
    first=report['blocks'][0]
    final=next((block for block in report['blocks'] if block['ready_s']>=seconds),report['blocks'][-1])
    if final!=first:
        report['after_first_x']=round((min(seconds,final['ready_s'])-first['ready_s'])/(final['elapsed_s']-first['elapsed_s']),2)
    rows=[r for r in state['utterances'] if r['start_s']<origin+seconds]
    report.update(utterances=len(rows),translated=sum(bool(r.get('translation_ru')) for r in rows),
        late=sum(any(s.get('late') for s in r.get('react_v5',{}).get('steps',[])) for r in rows))
    report['synthesized']=sum(bool(r.get('synthesis')) for r in rows)
    if not report['nonzero'] or not report['translated'] or report['synthesized']!=report['translated']:
        raise ValueError('No translated PCM or synthesis evidence.')
    save();print('PCM',generation,report,flush=True)
    return client.seq


def main():
    from engine.audio_translation.sessions import SessionStore
    from engine.pipeline import LocalPipeline
    from engine.audio_translation.translation.provider import MODEL
    from evals.media import playback_variant
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--components',type=Path,required=True)
    parser.add_argument('--voices',type=Path,required=True)
    parser.add_argument('--model',choices=('qwen35-4b-q8','q8'),default='q8')
    parser.add_argument('--dataset',type=Path,required=True,help='Directory containing manifest.json.')
    parser.add_argument('--clip',default='garden-en')
    parser.add_argument('--rate',type=float,default=1.)
    parser.add_argument('--range-server',action='store_true',help='Read the selected asset from a loopback TorrServer fixture.')
    parser.add_argument('--start',type=float,default=126.)
    parser.add_argument('--seconds',type=float,default=20.)
    parser.add_argument('--seek',type=float,default=248.)
    parser.add_argument('--after-seek',type=float,default=52.)
    args=parser.parse_args();out=args.output.resolve()
    if out.is_relative_to(Path(__file__).resolve().parents[2]):parser.error('Use a private output directory.')
    try:variant=playback_variant(args.dataset,args.clip)
    except ValueError as error:parser.error(str(error))
    for at,length in ((args.start,args.seconds),(args.seek,args.after_seek)):
        if not (at>=0 and length>0 and at+length<=variant['duration_s'] and args.rate>0):parser.error('Invalid playback range.')
    out.mkdir(parents=True,exist_ok=False)
    model=MODEL if args.model=='q8' else 'qwen3.5:4b-q8_0'
    pipeline=LocalPipeline(args.components,args.voices,out/'runtime',llm_model=model)
    store=SessionStore(out/'sessions',pipeline)
    result=dict(clip=args.clip,model=model,rate=args.rate,cold={},seek={},completed=False)
    fixture=None
    def save():(out/'summary.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    try:
        if args.range_server:
            from tests.test_torrserver_stream import RangeServer
            fixture=RangeServer(Path(variant['path']))
            source=dict(fixture.source,audio_stream_index=variant['audio_stream_index'])
        else:
            source=dict(kind='file',path=variant['path'],audio_stream_index=variant['audio_stream_index'])
        result['source_kind']=source['kind']
        save();start=time.monotonic()
        sid=store.create(dict(client='lab',mode='playback',profile=dict(id='ru-single-voice-react',version='5'),
            playback=dict(position_s=args.start,rate=args.rate,paused=False),recording=dict(save_text=True,save_inputs=True),
            source=source))['session_id']
        seq=consume(store,sid,args.start,args.seconds,0,start,args.rate,result['cold'],save)
        if fixture:result['requests_before_seek']=len(fixture.requests)
        result['seek_prepared']=store.snapshot(sid)['ready_until_s']>=args.seek
        start=time.monotonic()
        store.playback(sid,dict(command_seq=seq+1,position_s=args.seek,action='seek',paused=False))
        consume(store,sid,args.seek,args.after_seek,seq+1,start,args.rate,result['seek'],save)
        result['completed']=True
        if result['cold']['stalls'] or result['seek']['stalls']:return 1
        return 0
    finally:
        try:store.close()
        finally:
            if fixture:
                fixture.close()
                result.update(requests=len(fixture.requests),asset_bytes=fixture.source['size'],
                              requested_bytes=sum(end-start+1 for start,end in fixture.requests))
            save()


if __name__=='__main__':raise SystemExit(main())
