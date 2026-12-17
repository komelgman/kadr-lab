"""Narrow controller-side port for the media worker. No model imports."""
from weakref import WeakSet
from threading import Lock
import time
from engine.shared.process import Worker
from engine.shared.instrumentation import observe


def create_service(**config):
    from engine.media.service import MediaService
    return MediaService(**config)


class MediaClient:
    def __init__(self, factory=create_service, **config):
        self.worker = Worker('kadr-media', factory, **config)
        self._held = WeakSet()
        self._call_lock = Lock()
        self.ready = {}

    def tracks(self, source):
        return self.worker.call('tracks', str(source), timeout=15)

    def extract_track(self, source, index, limit):
        return self.worker.call('extract_track', (str(source),index,limit), timeout=45)

    def describe(self, source):
        return self.worker.call('describe', source, timeout=30)

    def run(self, action, job, report, check, **params):
        # The active handle snapshot and the returned handles form one transaction.
        # Never let a concurrent media request collect a buffer in transit.
        queued = time.monotonic()
        with self._call_lock:
            check()
            started = time.monotonic()
            result = self._run(action, job, report, check, **params)
            if 'react_v5' in job:
                job['_media_wait_s'] = started - queued
                job['_media_execution_s'] = time.monotonic() - started
            return result

    def _run(self, action, job, report, check, **params):
        context = job['context']
        payload = {k:job[k] for k in ('range','directory','source','track','access_scope',
                   'observation_until_s','react_v5') if k in job}
        if action == 'recognize':
            payload['analysis_state'] = job.get('analysis_state',{})
            payload['speech_boundary'] = job.get('speech_boundary',False)
        payload['view'] = {k:job['view'][k] for k in ('session_id','generation','profile','models',
                           'range') if k in job['view']}
        if action == 'recognize':
            for key in ('audio_streams', 'source_duration_s'):
                if key in job['view']:
                    payload['view'][key] = job['view'][key]
        if action in ('synthesize','prepare_mix','mix'):
            payload['view']['utterances'] = job['view'].get('utterances',[])
        keys = ['voice_sha','rate','language']
        if action == 'recognize':
            keys.append('source_prefix')
        if action in ('synthesize','prepare_mix','mix'):
            keys.append('synthesis')
        if action == 'mix':
            keys.extend(('original','vocals','prepared_synthesis'))
        payload['context'] = {k:context[k] for k in keys if k in context}
        stage = {'mix':'mix','synthesize':'synthesis','prepare_mix':'synthesis',
                 'repeat_audio':'translation'}.get(action,params.get('stage') or 'recognition')
        with observe(job, 'media.'+action, stage, parameters={'range':job.get('range')}) as op:
            response = self.worker.call(action, (payload,params,{h.key for h in self._held}), job=job,
                                        report=report, check=check, timeout=240)
            op.result = dict(process_id=self.worker.pid)
        if action == 'prepare':
            self.ready = dict(response['result'], pid=self.worker.pid)
        for handle in response['handles']:
            self._held.add(handle)
        if action == 'recognize':
            job.setdefault('analysis_state',{}).update(response['analysis_state'])
            context.pop('source_prefix',None)
            context.pop('source_tail',None)
        if action == 'mix':
            context.pop('prepared_synthesis',None)
        context.update(response['context'])
        return response['result']

    def close(self):
        self.worker.close()
        self.ready.clear()
