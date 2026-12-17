"""History acceptance over real stores and HTTP, with deterministic inference."""
import json,sys,threading,time,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from lab.application import Application
from lab.server import create_server
from engine.audio_translation.sessions import SessionStore
from engine.server import create_server as engine_server
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_processing import FakePipeline

class Pipeline(FakePipeline):
    def recognize(self,job,report,check):
        result=super().recognize(job,report,check)
        if os.environ.get('FILTER_FIXTURE'):
            import copy
            first=result['utterances'][0]
            first.update(speaker_id='source-1-speaker-1',acoustic_class='female',grammatical_gender='male',overlap=False,source_analysis=dict(availability='available',basis='original_audio'))
            second=copy.deepcopy(first);second.update(utterance_id='u2',start_s=11.4,end_s=12.2,speaker_id='source-1-speaker-2',acoustic_class='male',grammatical_gender='female')
            third=copy.deepcopy(first);third.update(utterance_id='u3',start_s=12.5,end_s=13.5,speaker_id=None,acoustic_class='unknown',grammatical_gender='unknown',overlap=True)
            result['utterances']=[first,second,third]

        if os.environ.get('REVIEW_FIXTURE'):
            import copy
            first=result['utterances'][0]
            first.update(original_text='ASR source A',vad_coverage=.85,asr=dict(avg_logprob=-.2,no_speech_prob=.01),speaker_id='source-1-speaker-1',acoustic_class='female',grammatical_gender='unknown',overlap=False,source_analysis=dict(availability='available',basis='original_audio',grammar_basis='unavailable'))
            second=copy.deepcopy(first);second.update(utterance_id='u2',start_s=12,end_s=13,original_text='ASR source B',speaker_id='source-1-speaker-2',acoustic_class='male',source_analysis=dict(availability='insufficient_audio',grammar_basis='unavailable'))
            result['utterances']=[first,second]
        import wave,struct,math
        for stage,hz in [('original',330),('speech',440),('background',220)]:
            path=job['directory']/(stage+'.wav')
            with wave.open(str(path),'wb') as audio:
                audio.setnchannels(2);audio.setsampwidth(2);audio.setframerate(16000)
                audio.writeframes(b''.join(struct.pack('<hh',int(2000*math.sin(i*hz*2*math.pi/16000)),int(2000*math.sin(i*hz*2*math.pi/16000))) for i in range(64000)))
            result['artifacts'].append(dict(stage=stage,path=str(path),duration_s=4,offset_s=10))
        return result
    def translate(self,job,report,check):
        if not os.environ.get('REVIEW_FIXTURE'):return super().translate(job,report,check)
        ids=[r['utterance_id'] for r in job['view']['utterances']]
        with job['trace'].operation('llm.translation','translation',ids,input={'source':'fixture'}) as op:
            result=super().translate(job,report,check)
            for row in result['utterances']:
                row.update(verified_text='Verified source '+('A' if row['utterance_id']=='u1' else 'B'),translation_initial='Draft translation',translation_ru='Corrected translation',translation_check=dict(status='corrected',method='eo',reason='Negation corrected'))
                row['source_analysis']['grammar_basis']='unavailable'
            op.raw='fixture response';return result
    def mix(self,job,report,check):
        if os.environ.get('REVIEW_FIXTURE'):
            import copy,wave,struct,math
            rows=copy.deepcopy(job['view']['utterances']);artifacts=[]
            for row in rows:
                before=2.8 if row['utterance_id']=='u1' else 1.0
                row['synthesis']=dict(voice_id='fixture-narrator',voice_name='Test narrator',model='fixture-tts',seed=77,duration_s=before,sample_rate=16000)
                row['fit']=dict(tempo=before/.8,duration_s=.8,slot_end_s=row['end_s'])
                for stage,duration in [('tts_before_fit',before),('tts_after_fit',.8)]:
                    p=job['directory']/(row['utterance_id']+'-'+stage+'.wav');hz=440 if row['utterance_id']=='u1' else 880
                    with wave.open(str(p),'wb') as audio:
                        audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(16000)
                        audio.writeframes(b''.join(struct.pack('<h',int(2000*math.sin(i*hz*2*math.pi/16000))) for i in range(round(duration*16000))))
                    artifacts.append(dict(stage=stage,path=str(p),duration_s=duration,offset_s=row['start_s'],utterance_id=row['utterance_id']))
            job['view']['utterances']=rows;result=super().mix(job,report,check);result['artifacts']+=artifacts;return result
        synthesized=self.synthesize(job,'u1',report,check)
        job['view']['utterances']=synthesized['utterances']
        result=super().mix(job,report,check)
        raw=synthesized['artifacts'][0]
        result['artifacts']+=synthesized['artifacts']+[dict(raw,stage='tts_after_fit')]
        return result

root=Path(sys.argv[1]);root.mkdir(parents=True,exist_ok=True)
metadata=root/'fixture-meta.json'
def ready(store,sid):
    deadline=time.monotonic()+10
    while time.monotonic()<deadline:
        view=store.snapshot(sid)
        if view['state']!='processing':return view
        time.sleep(.01)
    raise AssertionError('Fixture timed out')

if not metadata.exists():
    from engine.audio_translation.sessions import SessionStore as SessionStore
    pipeline=Pipeline();store=SessionStore(root/'engine/sessions',pipeline)
    result={}
    for name,save in [('saved',True),('hidden',False),('failed',False)]:
        source=root/(name+'.mp4');source.write_bytes(b'fixture')
        payload=dict(client='lab',mode='playback',source=dict(kind='file',path=str(source)),
            profile=dict(id='ru-single-voice-react',version='5'),range=dict(from_s=10,to_s=14),recording=dict(save_text=save,save_inputs=save and not bool(os.environ.get('REVIEW_FIXTURE')),save_stage_audio=['original','speech','background','tts_before_fit','tts_after_fit','mix'] if save else []))
        sid=store.create(payload)['session_id'];ready(store,sid)
        if name=='saved':result['recognized_revision']=store.snapshot(sid,1)['utterances'][0]['revision_id']
        pipeline.translation_error=name=='failed'
        store.process(sid,dict(stage='translation'));ready(store,sid)
        if name=='saved':
            store.process(sid,dict(stage='mix'));ready(store,sid)
            old=store.snapshot(sid,generation=1)['utterances'][0]['revision_id']
            store.process(sid,dict(stage='translation'));ready(store,sid)
            result['old_revision']=old
        result[name]=sid
        store.cancel(sid);source.unlink()
    store.close()
    metadata.write_text(json.dumps(result),encoding='utf-8')

class NoInference:
    def close(self):pass
    def __getattr__(self,name):
        raise AssertionError('Historical read attempted inference: '+name)
store=SessionStore(root/'engine/sessions',NoInference())
service=engine_server(store,'fixture-engine-token')
threading.Thread(target=service.serve_forever,daemon=True).start()
pending_binding=None
if os.environ.get('WORKFLOW_REVIEW_FIXTURE'):
    result=json.loads(metadata.read_text(encoding='utf-8'));saved=result['saved']
    job=dict(view=store.snapshot(saved))
    recorder=store.recorder(job)
    with recorder.operation('llm.eo_check','translation',['u1']) as op:
        op.result={'lines':[None]};op.raw='{"lines":[null]}'
    result['malformed_operation']=recorder.opids[-1];recorder.bind()
    pending_binding=store.recorder(job)
    with pending_binding.operation('llm.late','translation',['u1']):pass
    result['late_operation']=pending_binding.opids[-1]
    metadata.write_text(json.dumps(result),encoding='utf-8')
class FixtureApplication(Application):
    def dispatch(self,action,args):
        if action=='fixture/bind' and pending_binding:
            pending_binding.bind();return dict(ok=True)
        return super().dispatch(action,args)
app=FixtureApplication(root)
app.engine.connection=dict(url=f'http://127.0.0.1:{service.server_port}',token='fixture-engine-token')
server=create_server(app)
(root/'session.json').write_text(json.dumps(dict(url=f'http://127.0.0.1:{server.server_port}',token=app.token)),encoding='utf-8')
try:server.serve_forever(poll_interval=.1)
finally:
    app.stop();app.engine.close();store.close();service.shutdown();service.server_close();server.server_close()
