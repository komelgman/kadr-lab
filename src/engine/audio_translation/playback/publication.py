"""Publish one contiguous prepared PCM piece using the session's generation gate."""
import copy
import hashlib
import time
from engine.audio_translation.playback.audio import RATE,FRAME_BYTES
from engine.audio_translation.playback.deadline import PlaybackClock


def publish(continuous,job,generation,part,result,check,*,reset_clock=False):
    store=continuous.store
    with store.lock:
        check();view=job['view'];audio=job['audio'];start=part['range']['from_s'];end=result['end_s']
        operation=part.get('operation_id')
        if operation:
            receipt=(start,end,hashlib.sha256(result['pcm']).digest())
            previous=job['committed_audio'].get(operation)
            if previous:
                if receipt!=previous:raise ValueError('Повтор операции содержит другой звук.')
                return previous[1]
        expected=view['audio_start_s']+audio.ready_frames/RATE
        if abs(start-expected)>.5/RATE or len(result['pcm'])!=(round(end*RATE)-round(start*RATE))*FRAME_BYTES:
            raise ValueError('Неверная непрерывность готовой озвучки.')
        prefix=part.get('publication_prefix',f'g{generation}-{round(start*RATE)}-')
        rows=copy.deepcopy(result.get('utterances',[]));mapping={r['utterance_id']:prefix+r['utterance_id'] for r in rows}
        observed=part.get('observation_until_s',part['range']['to_s'])
        for row in rows:
            if 'react_v5' in row:
                row['published_position_s']=view['playback']['position_s']
            if job.get('streaming_input'):
                row['asr_has_text']=bool(str(row.get('original_text') or '').strip())
                row.setdefault('available_until_s',max(observed,row.get('continuation',{}).get('observed_until_s',observed)))
                if 'react_v5' not in row:row['decision_position_s']=view['playback']['position_s']
            if isinstance(row.get('reasoning'),dict):
                from engine.audio_translation.reasoning.contracts import published_summary
                row['reasoning']=published_summary(row['reasoning'],mapping)
            row['utterance_id']=mapping[row['utterance_id']];row['generation']=generation
        ids={r['utterance_id'] for r in rows}
        view['utterances']=[r for r in view['utterances'] if r['utterance_id'] not in ids]+rows
        for artifact in result.get('artifacts',[]):
            artifact=dict(artifact)
            if artifact.get('utterance_id'):artifact['utterance_id']=mapping[artifact['utterance_id']]
            store._artifact(job,artifact)
        view['audio_url']=f"/api/v1/sessions/{view['session_id']}/audio/{generation}?key={job['media_key']}"
        audio.append(result['pcm']);position=view['audio_start_s']+audio.ready_frames/RATE
        if operation:job['committed_audio'][operation]=receipt
        if reset_clock and not job['parts'] and view['playback']['position_s']==view['audio_start_s']:
            job['playback_clock']=PlaybackClock(view['playback'],time.monotonic())
        from engine.shared.measurements import ready
        ready(part);job['parts'].append(dict(end_s=position,directory=part['directory']))
        job['voice_sha']=part['context'].get('voice_sha',job.get('voice_sha'))
        if result.get('execution_environment'):view['execution_environment']=result['execution_environment']
        view.update(state='active',ready_until_s=position,stage='streaming',revision=view['revision']+1,
            completed_stages=['recognition','translation','synthesis','mix'],models=result.get('models',{}),
            message='Озвучка готовится впереди просмотра.',waiting_reason=None)
        store._record(job,'chunk.completed');continuous.prune(job)
        store._write_result(job,job['generation_directory']/'state.json')
        return position
