"""Research labels for ORIGINAL audio and dialogue; independent of the TTS voice."""
from pathlib import Path
from time import perf_counter
from engine.media.recognition.acoustic import (AudEeringClassifier, _speaker_audio,
                                               _MIN_VOICE_SAMPLES, _VOICE_RATE, voice_parts)
from engine.media.recognition.diarization import Nemotron
from engine.shared.process import Worker
from engine.shared.model_paths import model_paths


def label_rows(rows,turns):
    result=[]
    for row in rows:
        start,end=row['start'],row['end'];active=[t for t in turns if min(end,t['end'])-max(start,t['start'])>.02]
        overlap=any(a['speaker']!=b['speaker'] and min(end,a['end'],b['end'])-max(start,a['start'],b['start'])>.05 for a in active for b in active)
        durations={}
        for turn in active:durations[turn['speaker']]=durations.get(turn['speaker'],0)+max(0,min(end,turn['end'])-max(start,turn['start']))
        ordered=sorted(durations,key=durations.get,reverse=True)
        single=not overlap and bool(ordered) and durations[ordered[0]]>=.65*(end-start) and (len(ordered)<2 or durations[ordered[1]]<.15)
        chosen=next((t for t in active if single and t['speaker']==ordered[0]),{})
        sid=chosen.get('speaker_id',chosen.get('speaker'))
        category=chosen.get('acoustic_class','unknown')
        result.append(dict(speaker_id=sid,acoustic_class=category,grammatical_gender='unknown',overlap=overlap if active else None,
            source_analysis=dict(availability='available' if active else 'insufficient_audio',basis='original_audio',method='nemotron3_streaming',
                acoustic_classifier=chosen.get('acoustic_sample', {}).get('classifier'),
                acoustic_score=chosen.get('score'),grammar_basis='not_analyzed')))
    return result

GRAMMAR_RULES='''Label the grammatical gender of the ORIGINAL speaker, based only on explicit source dialogue.
Use self-reference, explicit identity statements and unambiguous agreement in the supplied original language.
Do not infer gender from names, stereotypes, a Russian narrator, acoustics or another person mentioned in the line.
Female/male are grammatical labels for the speaker's own references, not biological facts.
Return unknown for ambiguous or absent evidence; not_applicable if the utterance has no personal speaker.
Return only the JSON schema. Do not translate or change the source text.'''

def grammar_labels(translator,rows,language):
    labels={}
    for offset in range(0,len(rows),8):
        batch=rows[offset:offset+8];keys={str(r['id']):dict(type='string',enum=['female','male','unknown','not_applicable']) for r in batch}
        schema=dict(type='object',properties=dict(lines=dict(type='object',properties=keys,required=list(keys),additionalProperties=False)),required=['lines'],additionalProperties=False)
        data=dict(language=language,lines=[dict(id=r['id'],text=r['text']) for r in batch])
        result=translator._chat(GRAMMAR_RULES,data,schema)
        lines=result.get('lines') if isinstance(result,dict) else None
        if not isinstance(lines,dict) or set(lines)!=set(keys) or any(v not in ('female','male','unknown','not_applicable') for v in lines.values()):raise ValueError('Некорректные грамматические метки.')
        labels.update({r['id']:lines[str(r['id'])] for r in batch})
    return labels

class SourceAnalyzer:
    def __init__(self, models, diarization=None):
        self.models=Path(models)
        self.diarization=diarization or model_paths(self.models.parent)['diarization']
        self.sd=self.category=self.device=None

    def load(self):
        if self.sd is not None:return
        category=AudEeringClassifier(self.models/'voice-grammar')
        worker=Worker('kadr-diarization', Nemotron, directory=str(self.diarization))
        try:
            worker.call('prepare', timeout=90)
        except BaseException:
            worker.close()
            raise
        self.sd,self.category=worker,category

    def close(self):
        if self.sd is not None:self.sd.close()
        self.sd=self.category=self.device=None

    def analyze(self,vocals,rate,scope,start,check):
        import numpy as np
        from scipy.signal import resample_poly
        self.load();check()
        mono=vocals.mean(axis=1) if vocals.ndim>1 else vocals
        audio=resample_poly(mono,_VOICE_RATE,rate).astype(np.float32)
        if not np.isfinite(audio).all() or len(audio)<512:return []
        self.device,turns=self.sd.call('analyze',(audio,scope,start),check=check,timeout=90)
        check();observed={}
        hints = {t['speaker']: t.pop('layer16_hint', None) for t in turns}
        for local in sorted({t['speaker'] for t in turns}):
            joined, strategy = _speaker_audio(audio, turns, local)
            trace = dict(strategy=strategy, samples=len(joined), rate=_VOICE_RATE, status='too_short')
            category='unknown';score=None
            if len(joined)>=_MIN_VOICE_SAMPLES:
                check()
                hint = hints[local]
                if hint is not None:
                    trace['layer16_score'] = hint[1]
                    trace['layer16_ms'] = round(hint[2], 3)
                use_probe = hint is not None and hint[0] != 'unknown'
                trace['classifier'] = 'nemotron16' if use_probe else 'audeering'
                started = perf_counter()
                try:
                    category, score = hint[:2] if use_probe else self.category.predict(voice_parts(joined))
                except InterruptedError:
                    raise
                except (OSError, ValueError, RuntimeError, ImportError) as exc:
                    if strategy != 'exclusive':
                        raise
                    # Optional recovery cannot invalidate existing speakers in this window.
                    trace.update(status='failed', error_type=type(exc).__name__)
                else:
                    trace.update(status='abstained' if category == 'unknown' else 'accepted',
                                 category=category, score=score)
                fallback_ms = 0 if use_probe else (perf_counter() - started) * 1000
                trace['elapsed_ms'] = round(fallback_ms + trace.get('layer16_ms', 0), 3)
            observed[local]=dict(acoustic_class=category,score=score,acoustic_sample=trace)
        check()
        return [dict(t,**observed[t['speaker']]) for t in turns]
