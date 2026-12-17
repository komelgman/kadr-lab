"""Real source acceptance with legacy Python imports forbidden in the engine."""
import json,os,subprocess,sys,time,uuid
from pathlib import Path
from urllib.request import Request,build_opener,ProxyHandler

SOURCE=Path(os.environ.get('ENGINE_SOURCE',str(Path(__file__).resolve().parents[1]))).resolve()
sys.path.insert(0,str(SOURCE))
from engine.shared.ownership import ProcessGroup
root=Path(sys.argv[1]).resolve()
root.mkdir(parents=True,exist_ok=False)
install=Path(os.environ['KADR_LAB_INSTALL'])
config=json.loads((install/'engine-runtime.json').read_text(encoding='utf-8-sig'))
instance=uuid.uuid4().hex;session=None;group=None;child=None
opener=build_opener(ProxyHandler({}));log=(root/'engine.log').open('ab')
marker=root/'legacy-import-attempt.txt'
code="""import sys,importlib.abc
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
marker=Path(sys.argv.pop(1))
class LegacyBlocker(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  first=fullname.split('.')[0]
  if first.startswith('dubbing_') or first in {'benchmark','actor_style','voice_features','profiled'}:
   marker.write_text(fullname,encoding='utf-8')
   raise ModuleNotFoundError('Legacy application import forbidden: '+fullname)
sys.meta_path.insert(0,LegacyBlocker())
import engine
if Path(engine.__file__).resolve().parent!=Path.cwd()/'engine':
 raise RuntimeError('Engine imported from outside ENGINE_SOURCE')
from engine.audio_translation.sessions import SessionStore
original_error=SessionStore._write_error
def private_debug_error(self,job,path,error):
 import traceback
 traceback.print_exception(error,file=sys.stderr)
 original_error(self,job,path,error)
SessionStore._write_error=private_debug_error
from engine.server import main
main()
"""
def api(method,path,body=None):
    req=Request(session['url']+'/api/v1/'+path,data=json.dumps(body,allow_nan=False).encode() if body is not None else None,headers={'X-Kadr-Token':session['token'],'Content-Type':'application/json'},method=method)
    with opener.open(req,timeout=15) as response:return json.load(response)
def ready(sid,timeout=300):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        value=api('GET','sessions/'+sid)
        if value['state']!='processing':
            assert value['state']=='ready',value.get('message');return value
        time.sleep(.2)
    raise AssertionError('Stage timed out')
try:
    args=[config['python'],'-B','-X','utf8','-c',code,str(marker),'--components',config['components'],'--data-dir',str(root/'engine'),'--instance-id',instance]
    if config.get('voice_bank'):args+=['--voice-bank',config['voice_bank']]
    if config.get('model_assets'):args+=['--model-assets-json',json.dumps(config['model_assets'])]
    if config.get('llm_model'):args+=['--llm-model',config['llm_model']]
    env=dict(os.environ,KADR_OLLAMA_DIR=config['ollama_dir'],OLLAMA_MODELS=str(Path(config['components'])/'ollama'))
    child=subprocess.Popen(args,cwd=SOURCE,env=env,stdout=log,stderr=log,stdin=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    for _ in range(200):
        assert child.poll() is None,'Engine startup failed; inspect owned engine.log'
        try:
            value=json.loads((root/'engine/engine-session.json').read_text(encoding='utf-8'))
            if value['instance_id']==instance:session=value;group=ProcessGroup(name=value['job_name']);break
        except (OSError,ValueError):pass
        time.sleep(.05)
    assert session,'Engine readiness timeout'
    payload=dict(client='kadr',mode='playback',source=dict(kind='file',path=os.environ['PROCESS_VIDEO']),profile=dict(id='ru-single-voice-react',version='5'),range=dict(from_s=15,to_s=35),recording=dict(save_text=True,save_inputs=True,save_stage_audio=['original','speech','background','tts_before_fit','tts_after_fit','mix']))
    if os.environ.get('WINDOW_MODE'):
        payload.pop('range');payload['playback']=dict(position_s=15,rate=1,paused=True)
        sid=api('POST','sessions',payload)['session_id'];deadline=time.monotonic()+360
        while time.monotonic()<deadline:
            state=api('GET','sessions/'+sid)
            assert state['state']!='failed',state.get('message')
            if state.get('ready_until_s',15)>15 and any(r.get('translation_ru') for r in state['utterances']):break
            time.sleep(.1)
        else:raise AssertionError('Real window timed out')
        assert state['utterances']
        api('POST','sessions/'+sid+'/close',{})
        operations={};cursor=None
        while True:
            page=api('GET','sessions/'+sid+'/trace?limit=200'+('&cursor='+cursor if cursor else ''))
            for event in page['items']:
                if 'operation' in event:operations[event['operation']['id']]=event['operation']
            cursor=page['next_cursor']
            if not cursor:break
        required={'chunk.v5_recognition','graph.node.translate','graph.node.finish',
                  'tool.v5_synthesis','tool.v5_mix','queue.v5_publication'}
        completed={o['kind'] for o in operations.values() if o['status']=='succeeded'}
        assert required<=completed,sorted(required-completed)
        assert len({a['stage'] for a in api('GET','sessions/'+sid+'/artifacts')['items'] if a['availability']=='available'})==6
        assert not marker.exists()
        result=dict(ok=True,realWindow=True,legacyImportsForbidden=True,readyUntil_s=state['ready_until_s'],utterances=len(state['utterances']),archivedStages=6)
        (root/'checks.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result),flush=True)
        raise SystemExit(0)
    sid=api('POST','sessions',payload)['session_id'];state=ready(sid)
    print('Owned recognition ready:',len(state['utterances']),'rows',flush=True)
    assert state['utterances']
    for stage in ['translation','mix']:
        api('POST','sessions/'+sid+'/process',dict(stage=stage));state=ready(sid)
        print('Owned',stage,'ready',flush=True)
    assert any(r.get('synthesis') for r in state['utterances'])
    artifacts=api('GET','sessions/'+sid+'/artifacts')['items']
    stages={a['stage'] for a in artifacts if a['availability']=='available'}
    assert len(stages)==6,stages
    assert not marker.exists(),'Legacy import was attempted'
    api('POST','sessions/'+sid+'/close',{})
    result=dict(ok=True,canonical_source=True,legacy_imports_forbidden=True,realASR=True,realTranslation=True,realTTSMix=True,utterances=len(state['utterances']),archivedStages=len(stages),session_id=sid)
    (root/'checks.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result),flush=True)
finally:
    if session and child and child.poll() is None:
        try:api('POST','shutdown',{});child.wait(timeout=40)
        except Exception:
            if group:group.terminate()
    if group:group.close()
    log.close()
