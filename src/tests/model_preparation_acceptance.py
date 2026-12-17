"""Explicit real-GPU acceptance against a freshly started installed engine.

Run from src. This script starts no second GPU host and closes only its own experiments.
All detailed evidence must be written to a private directory outside the repository.
"""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sqlite3
import sys
import time

if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from lab.adapters.engine import EngineClient,default_profile


def execute(client,scene,start,end,repeat):
    variant=next((v for v in scene['variants'] if v['kind']=='preview'),scene['variants'][0])
    # Feed caps access at the scene end. Avoid losing one sample to subtraction rounding.
    span=end-start
    if start+span<end:span=math.nextafter(span,math.inf)
    conditions=dict(source=dict(kind='file',path=variant['path'],audio_stream_index=variant['audio_stream_index']),
                    range=dict(from_s=start,to_s=end),profile=default_profile(),
                    experiment=dict(lookahead_s=span),
                    recording=dict(save_text=True,save_inputs=True,save_stage_audio=[]))
    saved=client.experiment_create(conditions,f'warmup-{repeat}')
    if saved['conditions']['source']['sha256']!=variant['sha256']:
        raise ValueError('Source does not match the release manifest')
    began=time.monotonic()
    run=client.experiment_start(saved['experiment_id'],expected_session='-')
    path='/api/v1/sessions/'+run['execution']['session_id']
    try:
        while time.monotonic()-began<360:
            view=client.request('GET',path)
            if view['state'] in ('failed','cancelled') or view.get('error'):
                raise RuntimeError(view.get('message') or 'Preparation trial failed')
            if view['stage']=='complete':
                return dict(state=view,elapsed_s=time.monotonic()-began)
            time.sleep(.25)
        raise TimeoutError('Preparation trial did not complete')
    finally:
        try:client.request('POST',path+'/close',{})
        finally:client.experiments.close()


def operations(database,sid):
    with sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True) as connection:
        connection.row_factory=sqlite3.Row
        return [dict(row) for row in connection.execute(
            'SELECT kind,stage,started_at,ended_at,duration_ms,status,details_json FROM operations WHERE session_id=? ORDER BY started_at',(sid,))]


def summarize(rows):
    seconds=lambda selected:sum((r['duration_ms'] or 0)/1000 for r in rows if selected(r))
    loads=[r for r in rows if r['kind'].startswith('runtime.load_') or r['kind']=='runtime.warmup_tts']
    nodes=[r for r in rows if r['kind']=='chunk.v5_recognition' or r['kind'].startswith('graph.node.')]
    ready=[json.loads(r['details_json'])['result'] for r in rows if r['kind']=='runtime.prepare' and r['details_json']]
    return dict(preparation_s=seconds(lambda r:r['kind']=='runtime.prepare'),
        recognition_s=seconds(lambda r:r['kind']=='chunk.v5_recognition'),
        llm_s=seconds(lambda r:r['kind'].startswith('llm.')),
        tts_s=seconds(lambda r:r['kind']=='model.tts'),
        load_counts=dict(Counter(r['kind'] for r in loads)),
        loads_succeeded=all(r['status']=='succeeded' for r in loads),
        loads_before_graph=bool(nodes) and all(r['ended_at'] and r['ended_at']<=min(n['started_at'] for n in nodes) for r in loads),
        ready=ready,
        stages_s={kind:seconds(lambda r:r['kind']==kind) for kind in ('llm.v5_translation','tool.v5_synthesis','tool.v5_mix','queue.v5_publication')})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine-session',type=Path,required=True)
    parser.add_argument('--release',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--clip-id',required=True)
    parser.add_argument('--from-s',type=float,default=0)
    parser.add_argument('--to-s',type=float,required=True)
    args=parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error('Use a private output directory outside the repository.')
    from lab.features.evaluation.dataset import GoldenRelease
    descriptor=json.loads(args.engine_session.read_text(encoding='utf-8'))
    api=EngineClient(args.output/'engine',args.output)
    api.connection=descriptor
    caps=api.request('GET','/api/v1/capabilities')
    if caps['profiles']!=[default_profile()]:parser.error('Expected a V5 engine.')
    scene=next((s for s in GoldenRelease(args.release).scenes() if s['clip_id']==args.clip_id),None)
    if not scene or not 0<=args.from_s<args.to_s<=scene['duration_s']:parser.error('Invalid clip or interval.')
    args.output.mkdir(parents=True,exist_ok=False)
    database=args.engine_session.parent/'history/history.sqlite3'
    report=dict(version=caps['version'],media_s=args.to_s-args.from_s,scope='model_lifetime_not_quality_or_realtime_playback',trials=[])
    log=args.engine_session.parent/'runtime/translator.log'
    load_messages=lambda:log.read_text(encoding='utf-8',errors='replace').count('msg="loaded runners"') if log.exists() else 0
    for repeat in range(2):
        before=load_messages()
        result=execute(api,scene,args.from_s,args.to_s,repeat+1)
        sid=result['state']['session_id'];summary=summarize(operations(database,sid))
        summary.update(session_id=sid,elapsed_s=result['elapsed_s'],utterances=len(result['state']['utterances']),
                       additional_ollama_loads=load_messages()-before)
        summary['processing_after_preparation_s']=result['elapsed_s']-summary['preparation_s']
        report['trials'].append(summary)
        (args.output/f'run-{repeat+1}.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        (args.output/'summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print('TIMING',repeat+1,json.dumps(summary,ensure_ascii=False),flush=True)
    first,second=report['trials']
    expected={'runtime.load_audio_models','runtime.load_source_analysis','runtime.load_llm','runtime.load_tts','runtime.warmup_tts'}
    assert expected<=set(first['load_counts']),'Engine was already warm, or preparation evidence is incomplete'
    assert all(first['load_counts'][kind]==1 for kind in expected),'Repeated model initialization in first window'
    assert first['loads_succeeded'] and first['loads_before_graph'],'Preparation failed or loaded models inside working graph'
    assert not second['load_counts'] and second['additional_ollama_loads']==0,'Models reloaded in repeat'
    assert all(trial['ready'] for trial in report['trials']),'Preparation evidence missing'
    identities={(ready['process_id'],ready['media_process_id'],ready['llm_process_id']) for trial in report['trials'] for ready in trial['ready']}
    assert len(identities)==1 and all(ready['synthesis_ready'] for trial in report['trials'] for ready in trial['ready']),'Model process or readiness changed'
    report['retention_verified']=True
    (args.output/'summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('RETENTION_VERIFIED',flush=True)


if __name__=='__main__':
    main()
