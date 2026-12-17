"""Media process. Model lifetime, audio arrays and CUDA ownership stay here."""
from engine.media.buffers import Buffers


class MediaService:
    def __init__(self, runtime=None, **config):
        if runtime is None:
            from engine.media.backends.runtime import ModelRuntime
            runtime = ModelRuntime(**config)
        self.runtime = runtime
        self.buffers = Buffers()

    def handle(self, action, payload, events):
        if action == 'tracks':
            from engine.media.tracks import inspect, local_path
            return inspect(local_path(payload))
        if action == 'extract_track':
            from engine.media.tracks import extract
            return extract(*payload)
        if action == 'describe':
            return self.runtime.describe(payload)
        job, params, active = payload
        self.buffers.retain(active)
        job['trace'] = events
        view, context = job['view'], job['context']
        owner = (view.get('session_id'), view.get('generation'))
        for name in ('original', 'vocals', 'source_prefix'):
            if name in context:
                context[name] = self.buffers.read(owner, context[name])
        prior = {}
        for uid, entry in context.get('synthesis',{}).items():
            samples = entry['wave']
            entry['wave'] = self.buffers.read(owner, samples)
            prior[uid] = (entry['wave'], samples)
        result = self.execute(action, job, params, events)
        events.check()
        out = {k:context[k] for k in ('voice_sha','rate','language') if k in context}
        handles = []

        def store(wave):
            samples = self.buffers.store(owner, wave)
            handles.append(samples.spans[0][0])
            return samples

        if action == 'recognize':
            if not result.get('needs_input'):
                out.update(rows=context['rows'], original=store(context['original']), vocals=store(context['vocals']))
            if 'source_tail' in context:
                out['source_tail']=store(context['source_tail'])
        if 'synthesis' in context:
            out['synthesis'] = {}
            for uid, item in context['synthesis'].items():
                wave = item['wave']
                ref = prior[uid][1] if uid in prior and wave is prior[uid][0] else store(wave)
                if uid in prior and wave is prior[uid][0]:
                    handles.extend(h for h, _, _ in ref.spans)
                out['synthesis'][uid] = dict(item, wave=ref)
        if 'prepared_synthesis' in context:
            out['prepared_synthesis'] = context['prepared_synthesis']
        return dict(result=result, context=out, handles=handles, analysis_state=job.get('analysis_state',{}))

    def execute(self, action, job, params, events):
        runtime = self.runtime
        report, check = events.report, events.check
        if action == 'prepare':
            runtime.prepare_audio(job, report, check)
            if params.get('stage') != 'recognition':
                from engine.media.synthesis.service import prepare
                prepare(runtime, job, report, check)
            return dict(environment=runtime.execution_environment() if job.get('access_scope') else None,
                        audio=True, tts=bool(getattr(runtime,'synthesis_warmed',False)),
                        source_analysis=runtime.source_analyzer is not None)
        if action == 'recognize':
            return runtime.recognize(job, report, check)
        if action == 'synthesize':
            return runtime.synthesize(job, params['utterance_id'], report, check)
        if action == 'prepare_mix':
            from engine.media.synthesis.service import prepare_mix
            return prepare_mix(runtime, job, report, check)
        if action == 'mix':
            return runtime.mix(job, report, check)
        if action == 'repeat_audio':
            from engine.media.recognition.service import repeat_audio
            return repeat_audio(runtime, job, params['start'], params['end'], check)
        raise ValueError('Неизвестная операция обработки медиа.')

    def close(self):
        self.runtime.close()
