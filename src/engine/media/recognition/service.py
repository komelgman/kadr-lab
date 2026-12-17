"""Application stage: recognition."""
from pathlib import Path
import hashlib
from engine.shared.instrumentation import observe

def repeat_audio(runtime,job,start,end,check):
    from engine.shared.audio import bounds,allowed
    if not allowed(dict(start_s=start,end_s=end),bounds(job)) or end-start>8:
        raise ValueError('Повтор ASR находится за разрешённой границей.')
    if hasattr(runtime,'media'):
        return runtime.media.run('repeat_audio',job,None,check,start=start,end=end)
    engine=runtime.ensure(job,lambda *a,**k:None,check)
    if 'source' in job and engine.source != job['source']:
        raise ValueError('Повтор ASR относится к другому источнику.')
    check();original=engine.read_source(start,end);check()
    from scipy.signal import resample_poly
    import numpy as np
    from engine.shared.audio import RATE
    mono=resample_poly(original.mean(axis=1),16000,RATE).astype(np.float32)
    with observe(job,'model.asr_retry','translation',parameters=dict(from_s=start,to_s=end,model='whisper-large-v3-turbo')) as operation:
        check();segments,info=engine.recognize(mono,[]);check()
        text=' '.join(r.text.strip() for r in segments if r.text.strip())
        operation.result=dict(language=info.language,segment_count=len(segments));operation.raw=text
        return text

def source_info(runtime, job):
    from engine.media.torrserver import TorrentSource
    from engine.shared.errors import APIError
    source=job['source']
    view=job.get('view',{})
    from engine.media.pcm import PCMSource
    if isinstance(source,PCMSource):return source.describe()
    if isinstance(source,TorrentSource) and view.get('audio_streams') and view.get('source_duration_s'):
        # Session creation already probed this torrent file. Each new read still verifies its range.
        info=dict(duration=view['source_duration_s'],tracks=view['audio_streams'])
    else:
        info=runtime.describe(source)
    if job['track'] is not None:
        track=next((t for t in info['tracks'] if t['index']==job['track']),None)
        if track is None:
            raise APIError('В исходнике нет выбранной аудиодорожки.',422,'invalid_stream')
        info['track']=track
    return info


def run(runtime, job, report, check):
    engine=runtime.ensure(job,report,check)
    import numpy as np
    import soundfile as sf
    from scipy.signal import resample_poly
    from engine.media.backends.models import torch
    from engine.shared.audio import RATE
    from engine.media.recognition.words import group_words

    check()
    engine.clear_session()
    engine.source=job["source"]
    engine.directory=job["directory"]
    from engine.media.torrserver import TorrentSource
    streaming=isinstance(engine.source,TorrentSource)
    if streaming:report('Ожидание данных TorrServer…',waiting_reason='source_data')
    engine.info=source_info(runtime,job)
    start,end=job["range"]["from_s"],job["range"]["to_s"]
    if end>engine.info["duration"]+.01:
        raise ValueError("Конец отрезка выходит за длительность видео.")
    if not streaming:report("Читаем выбранный отрезок аудио…")
    split_on_word=False
    if job.get('speech_boundary') or 'source_prefix' in job['context']:
        from engine.media.recognition.speech_boundary import read_block,speech_end
        with observe(job,'media.speech_boundary','recognition',parameters=dict(from_s=start,to_s=end)) as op:
            detector=speech_end if job.get('speech_boundary') else None
            if job.get('speech_boundary')=='stream':
                detector=lambda audio,rate:speech_end(audio,rate,streaming=True)
            original,end=read_block(engine.read_source,job['context'],start,end,RATE,detector)
            from engine.media.recognition.speech_boundary import MAX_INPUT_S
            if original is None and len(job['context']['source_tail'])>=round(MAX_INPUT_S*RATE):
                original=job['context'].pop('source_tail')
                end=job['range']['to_s']
                split_on_word=True
            op.result=dict(processed_to_s=None if split_on_word else end,carried_frames=len(job['context'].get('source_tail',())))
            if original is None:
                return dict(processed_to_s=start,utterances=[],needs_input=True)
    else:
        original=engine.read_source(start,end)
    check()
    report("Отделяем речь от фонового звука…",**(dict(waiting_reason="preparing_dub") if streaming else {}))
    from engine.media.recognition.reproducibility import separation_random,SEPARATION_SEED,SEPARATION_SHIFTS
    with observe(job,"model.separation","recognition",parameters=dict(model="htdemucs",sample_rate=RATE,frames=len(original),input_sha256=hashlib.sha256(original.tobytes()).hexdigest(),random_seed=SEPARATION_SEED,shifts=SEPARATION_SHIFTS)) as operation:
        with separation_random(),torch.inference_mode():
            _,stems=engine.separator.infer(torch.from_numpy(original.T.copy()),sample_rate=RATE)
        vocals=stems["vocals"].detach().cpu().numpy().T.copy()
        operation.result=dict(frames=len(vocals),sample_rate=RATE,output_sha256=hashlib.sha256(vocals.tobytes()).hexdigest(),audio_stage="speech")
    del stems
    torch.cuda.empty_cache()
    check()
    report("Распознаём речь и временные границы реплик…")
    mono=resample_poly(vocals.mean(axis=1),16000,RATE).astype(np.float32)
    with observe(job,"model.asr","recognition",parameters=dict(model="whisper-large-v3-turbo",sample_rate=16000,frames=len(mono),input_sha256=hashlib.sha256(mono.tobytes()).hexdigest())) as operation:
        segments,info=engine.recognize(mono,[])
        operation.raw=[dict(text=r.text,start=float(r.start),end=float(r.end),avg_logprob=float(r.avg_logprob),no_speech_prob=float(r.no_speech_prob),
            words=[dict(word=w.word,start=float(w.start),end=float(w.end),probability=float(w.probability)) for w in r.words or []]) for r in segments]
        operation.result=dict(language=info.language,segment_count=len(segments))
    if split_on_word:
        from engine.media.recognition.speech_boundary import word_cut
        cut=word_cut(segments,end-start)
        if cut is None:
            raise ValueError('Продолжительная речь без паузы. Не удалось определить границу слова.')
        count=round(cut*RATE)
        job['context']['source_tail']=original[count:].copy()
        original,vocals=original[:count],vocals[:count]
        end=(round(start*RATE)+count)/RATE
        from types import SimpleNamespace
        segments=[SimpleNamespace(no_speech_prob=s.no_speech_prob,avg_logprob=s.avg_logprob,
                                  words=[w for w in s.words or [] if w.end<=cut]) for s in segments]
    from engine.media.recognition.analysis import SourceAnalyzer, label_rows
    from engine.media.recognition.acoustic import acoustic_profile
    from engine.media.recognition.diarization import profile as diarization_profile
    report("Анализируем исходных говорящих и акустические признаки…")
    analysis_failed=False
    try:
        with observe(job,"model.source_analysis","recognition",parameters=dict(basis="original_audio",**diarization_profile(),**acoustic_profile())) as operation:
            if getattr(runtime,'source_analysis_error',None):raise ValueError('Модели исходных говорящих недоступны.')
            if runtime.source_analyzer is None:runtime.source_analyzer=SourceAnalyzer(runtime.assets['source_analysis'],runtime.assets.get('diarization'))
            view=job['view']
            scope=(view.get('session_id'),view.get('generation'),engine.info['track']['index'])
            turns=runtime.source_analyzer.analyze(original,RATE,scope,start,check)
            operation.result=dict(diarization_device=runtime.source_analyzer.device,turn_count=len(turns),
                                  speakers=sorted({r["speaker_id"] for r in turns if r["speaker_id"]}),
                                  acoustic_samples={r["speaker_id"]: r["acoustic_sample"] for r in turns
                                                    if r.get("speaker_id") and "acoustic_sample" in r})
    except InterruptedError:raise
    except (OSError,ValueError,RuntimeError,ImportError):
        check();turns=[];analysis_failed=True
    rows=group_words(segments,turns,0,end-start,join_orphans=job.get('react_v5',{}).get('assemble',False))
    labels=label_rows(rows,turns)
    if analysis_failed:
        for label in labels:label["source_analysis"]["availability"]="unavailable"
    else:
        for label in labels:label["source_analysis"]["diarization_device"]=runtime.source_analyzer.device
    public,artifacts=[],[]
    for index,row in enumerate(rows):
        check()
        row["start"]=max(0,row["start"])
        row["end"]=min(end-start,row["end"])
        if row["end"]<=row["start"]: continue
        uid=f"u{index+1:04d}"
        row["utterance_id"]=uid
        covered=sum(max(0,min(row["end"],v["end"])-max(row["start"],v["start"])) for v in engine.vad_intervals)
        row["vad_coverage"]=round(min(1,covered/max(.001,row["end"]-row["start"])),3)
        public.append(dict(utterance_id=uid,start_s=start+row["start"],end_s=start+row["end"],
                           original_text=row["text"],verified_text=None,translation_ru=None,
                           status="recognized",**labels[index],
                           asr=dict(row.get("asr",{})),vad_coverage=row["vad_coverage"],clips=[]))
        a,b=round(row["start"]*RATE),round(row["end"]*RATE)
        path=job["directory"]/(uid+"-original.wav")
        sf.write(path,original[a:b],RATE,subtype="PCM_16")
        artifacts.append(dict(stage="original",utterance_id=uid,path=str(path),
                              duration_s=(b-a)/RATE,offset_s=start+row["start"]))
    for stage,wave in [("original",original),("speech",vocals),("background",original-vocals)]:
        check()
        path=job["directory"]/(stage+".wav")
        sf.write(path,wave,RATE,subtype="PCM_16")
        artifacts.append(dict(stage=stage,path=str(path),duration_s=len(wave)/RATE,offset_s=start))
    check()
    job["context"].update(original=original,vocals=vocals,rows=rows,language=info.language,rate=RATE)
    return dict(language=info.language,source_duration_s=engine.info["duration"],
                **(dict(processed_to_s=end) if job.get("speech_boundary") else {}),
                audio_stream_index=engine.info["track"]["index"],
                audio_streams=[dict(index=t["index"],language=t.get("language","und"),title=t.get("title","")) for t in engine.info["tracks"]],
                utterances=public,artifacts=artifacts,
                models=dict(asr="whisper-large-v3-turbo",separation="htdemucs"))
