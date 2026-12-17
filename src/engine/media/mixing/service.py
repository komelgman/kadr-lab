"""Application stage: mixing."""
from pathlib import Path
import hashlib
from engine.shared.instrumentation import observe
from engine.media.mixing.timing import following_boundary,placement

def run(runtime, job, report, check):
    import copy
    import numpy as np
    import soundfile as sf
    from engine.media.mixing.audio import compose
    engine=runtime.ensure(job,report,check)
    context=job["context"]
    original,vocals,rate=context["original"],context["vocals"],context["rate"]
    rows=copy.deepcopy(job["view"]["utterances"])
    artifacts,placements=[],[]
    prepared=context.pop("prepared_synthesis",{})
    start,end=job["range"]["from_s"],job["range"]["to_s"]
    parallel_voices=job['view'].get('profile',{}).get('version')=='5'
    for index,row in enumerate(rows):
        check()
        if not row.get("translation_ru"): continue
        result=prepared.get(row["utterance_id"])
        if result is None:result=runtime.synthesize(job,row["utterance_id"],report,check)
        updated=next(r for r in result["utterances"] if r["utterance_id"]==row["utterance_id"])
        row.update(updated)
        artifacts.extend(result["artifacts"])
        wave=context["synthesis"][row["utterance_id"]]["wave"].copy()
        if context["synthesis"][row["utterance_id"]]["rate"]!=rate:
            raise ValueError("Частота синтеза несовместима с миксом.")
        report(f"Укладываем реплику {index+1} из {len(rows)} по времени…")
        if parallel_voices:
            following=following_boundary(rows,index,end)
        else:
            following=rows[index+1]["start_s"] if index+1<len(rows) else end
        left,right,tempo=placement(row,start,len(original),following,len(wave),rate)
        if tempo>1.:
            wave=engine.fit_audio(wave,tempo,dict(eq_hz=[250,4000],eq_gain_db=[0.,0.]))
        check()
        if len(wave)>right-left+round(.03*rate):
            raise ValueError("Русская реплика не поместилась в свой интервал.")
        wave=wave[:right-left]
        if not len(wave) or not np.isfinite(wave).all(): raise ValueError("Не удалось уложить русскую реплику.")
        target=float(np.clip(np.sqrt(np.mean(vocals[left:right]**2)),.05,.18))
        wave*=min(target/max(float(np.sqrt(np.mean(wave**2))),1e-8),
                  .8/max(float(np.abs(wave).max()),1e-8))
        ramp=min(round(.008*rate),len(wave)//2)
        if ramp:
            wave[:ramp]*=np.linspace(0,1,ramp)
            wave[-ramp:]*=np.linspace(1,0,ramp)
        placements.append(dict(utterance_id=row["utterance_id"],start_frame=left,end_frame=right,wave=wave))
        path=job["directory"]/(row["utterance_id"]+"-fit.wav")
        sf.write(path,wave,rate,subtype="PCM_16")
        artifacts.append(dict(stage="tts_after_fit",utterance_id=row["utterance_id"],
                              path=str(path),duration_s=len(wave)/rate,offset_s=row["start_s"]))
        row.update(status="mixed",fit=dict(tempo=tempo,duration_s=len(wave)/rate,
                                           slot_end_s=start+right/rate))
    check()
    report("Сводим русский голос с исходным фоном…")
    mixed=compose(original,vocals,placements,rate,allow_overlap=parallel_voices,
                  block_frames=rate if parallel_voices else None)
    path=job["directory"]/"mix.wav"
    sf.write(path,mixed,rate,subtype="PCM_16")
    check()
    artifacts.append(dict(stage="mix",path=str(path),duration_s=len(mixed)/rate,offset_s=start))
    return dict(utterances=rows,artifacts=artifacts,ready_from_s=start,ready_until_s=end,
                audio_start_s=start,mixed_utterances=len(placements),
                models=dict(job["view"].get("models",{}),tts="ZONOS3-Mini"))
