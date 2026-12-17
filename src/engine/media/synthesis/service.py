"""Application stage: synthesis."""
from pathlib import Path
import hashlib
import re
from engine.shared.instrumentation import observe


def voice_text(text):
    """Sentence case for a standalone Russian word, keeping the translated caption intact."""
    if re.fullmatch(r'[а-яё]+[.!?]',text):
        return text[0].upper()+text[1:]
    return text


def speech_context(row):
    """Metadata for the voice stage. A single-voice backend currently only speaks the text."""
    keys=('speaker_id','grammatical_gender','addressee_id','addressee_grammatical_gender',
          'start_s','end_s','overlap','acoustic_class')
    extra=('language','source_ids','addressee_candidates','referents')
    info=row.get('react_v5',{})
    result={**{k:row[k] for k in keys if k in row},**{k:info[k] for k in extra if k in info}}
    hints=[{k:cue[k] for k in ('source_id','language','start_s','end_s','overlap_s','annotations') if k in cue}
           for cue in (row.get('subtitle_context') or {}).get('cues',[])
           if cue.get('overlap_s',0)>0 and cue.get('annotations')]
    if hints:result['subtitle_hints']=hints
    return result

def prepare(runtime,job,report,check):
    from engine.media.synthesis.voice import voice_reference
    engine=runtime.ensure(job,report,check)
    voice=voice_reference(runtime.voice_bank,expected_sha=job['context'].get('voice_sha'))
    if engine.generate is None:
        with observe(job,'runtime.load_tts','synthesis') as operation:
            report('Загружаем ZONOS3-Mini и выбранного русского диктора…')
            from engine.media.backends.zonos import load_zonos
            engine.generate,rate,metadata=load_zonos(runtime.assets['zonos_root'],runtime.assets['zonos_runtime'],{},'fast',False,
                reference_paths=[voice['reference']],max_tokens=450,cancelled=lambda:engine.cancelled())
            engine.references={voice['reference_sha256']:0}
            runtime.synthesis_rate=rate;runtime.synthesis_warmed=False
            operation.result=metadata
    check()
    if voice['reference_sha256'] not in engine.references:
        with observe(job,'runtime.load_voice','synthesis'):
            engine.references[voice['reference_sha256']]=engine.generate.add_reference(voice['reference'])
    if not getattr(runtime,'synthesis_warmed',False):
        with observe(job,'runtime.warmup_tts','synthesis'):
            report('Прогреваем синтез русской речи…')
            def attempt(parameters):
                return observe(job,'model.tts_warmup','synthesis',attempt=parameters['attempt'],
                               parameters=dict(parameters,model='ZONOS3-Mini',voice_id=voice['voice_id']))
            engine.synthesis('Проверка голоса.',voice,{},[],observation=attempt)
            check();runtime.synthesis_warmed=True
    job['context']['voice_sha']=voice['reference_sha256']

def run(runtime, job, utterance_id, report, check):
    engine=runtime.ensure(job,report,check)
    if engine.generate is None or not getattr(runtime,'synthesis_warmed',False):
        raise ValueError('Модель озвучки не подготовлена. Запустите обработку заново.')
    import copy
    import numpy as np
    import soundfile as sf
    from engine.media.synthesis.voice import voice_reference
    voice=voice_reference(runtime.voice_bank,expected_sha=job["context"].get("voice_sha"))
    job["context"]["voice_sha"]=voice["reference_sha256"]
    rows=copy.deepcopy(job["view"]["utterances"])
    row=next(r for r in rows if r["utterance_id"]==utterance_id)
    text=voice_text(row["translation_ru"])
    cache=job["context"].setdefault("synthesis",{})
    saved=cache.get(utterance_id)
    if saved and saved["text"]==text and saved["reference_sha256"]==voice["reference_sha256"]:
        wave=saved["wave"]
        rate=saved["rate"]
    else:
        rate=runtime.synthesis_rate
        check()
        report("Синтезируем выбранную русскую реплику…")
        def attempt(parameters):
            return observe(job,'model.tts','synthesis',[utterance_id],attempt=parameters['attempt'],input=dict(text=text),parameters=dict(parameters,model='ZONOS3-Mini',voice_id=voice['voice_id'],reference_sha256=voice['reference_sha256'],seed=voice['seed']))
        voice_input={'input':speech_context(row)} if 'react_v5' in row else {}
        with observe(job,'synthesis.replica','synthesis',[utterance_id],**voice_input) as operation:
            wave=engine.synthesis(text,voice,{},[],observation=attempt)
            operation.result=dict(frames=len(wave),sample_rate=rate,output_sha256=hashlib.sha256(wave.tobytes()).hexdigest(),audio_stage="tts_before_fit")
        check()
        if len(wave)<rate*.1 or not np.isfinite(wave).all() or np.max(np.abs(wave))<.001:
            raise ValueError("Модель не сформировала слышимую русскую реплику.")
        peak=float(np.max(np.abs(wave)))
        if peak>.98: wave=wave*(.98/peak)
        cache[utterance_id]=dict(text=text,wave=wave,rate=rate,reference_sha256=voice["reference_sha256"])
    check()
    path=job["directory"]/(utterance_id+"-tts.wav")
    sf.write(path,wave,rate,subtype="PCM_16")
    duration=len(wave)/rate
    row.update(status="synthesized",synthesis=dict(model="ZONOS3-Mini",voice_id=voice["voice_id"],
                voice_name=voice["name"],reference_sha256=voice["reference_sha256"],seed=voice["seed"],duration_s=duration,sample_rate=rate))
    if text!=row["translation_ru"]:
        row["synthesis"]["text_adjustment"]="isolated_word_case"
    return dict(utterances=rows,voice=dict(id=voice["voice_id"],name=voice["name"],reference_sha256=voice["reference_sha256"]),
                artifacts=[dict(stage="tts_before_fit",utterance_id=utterance_id,path=str(path),
                                duration_s=duration,offset_s=row["start_s"])])


def prepare_mix(runtime,job,report,check):
    prepared={}
    for row in job['view']['utterances']:
        check()
        if row.get('translation_ru'):
            prepared[row['utterance_id']]=runtime.synthesize(job,row['utterance_id'],report,check)
    check()
    job['context']['prepared_synthesis']=prepared
