"""Record exact production requests; model fixtures never see reference assertions."""
import copy,time
from types import SimpleNamespace
from engine.audio_translation.translation.provider import Translator
from engine.context.subtitles.prompt import pack
from evals.contracts import digest


class ReplayMismatch(ValueError):pass


class RecordedTranslator(Translator):
    def __init__(self,model=None,responses=(),recorded=None,original_mode=None):
        self.model=model;self.responses=list(copy.deepcopy(responses));self.recorded=copy.deepcopy(recorded)
        self.original_mode=original_mode or ('local' if model is not None else 'scripted')
        from engine.audio_translation.translation.provider import MODEL
        self.model_id=getattr(model,'model_id',MODEL)
        self.calls=[];self.latencies=[];self.check=lambda:None;self.trace_kind='llm.eval'
        self.measurements={};self.trace_map={};self.trace=None
        self.replay_error=None
        self.process=SimpleNamespace(poll=lambda:None)

    def _chat(self,system,data,schema):
        return self._record(system,data,schema,resident='react_v5' in (self.measurements or {}))

    def resident_chat(self,system,data,schema):
        return self._record(system,data,schema,resident=True)

    def _record(self,system,data,schema,*,resident=False):
        self.check();packed_system,packed_data=pack(system,data)
        request=copy.deepcopy(dict(system=packed_system,data=packed_data,schema=schema))
        if resident:request['transport']='ollama-native'
        call=dict(request=request,request_sha256=digest(request));index=len(self.calls)
        self.calls.append(call);started=time.monotonic()
        try:
            if self.recorded is not None:
                if index>=len(self.recorded):raise ReplayMismatch('Recorded responses exhausted.')
                previous=self.recorded[index]
                if previous.get('request_sha256')!=digest(request) or previous.get('request')!=request:
                    raise ReplayMismatch('Recorded request differs in prompt, observations, schema or order.')
                if 'error' in previous:
                    error=previous['error'];kind={'OSError':OSError,'TimeoutError':TimeoutError,'TypeError':TypeError}.get(error['type'],ValueError)
                    raise kind(error['message'])
                response=copy.deepcopy(previous['response'])
            elif self.model is not None:
                for name in ('check','trace_kind','measurements','trace_map','trace'):setattr(self.model,name,getattr(self,name))
                # LocalTranslator performs pack itself; the recorded request is its resulting wire input.
                response=(self.model.resident_chat if resident else self.model._chat)(system,data,schema)
            else:
                if index>=len(self.responses):raise ValueError('Scripted responses exhausted.')
                response=copy.deepcopy(self.responses[index])
            call['response']=copy.deepcopy(response)
            return response
        except ReplayMismatch as error:
            self.replay_error=error
            raise
        except Exception as error:
            call['error']=dict(type=type(error).__name__,message=str(error))
            raise
        finally:self.latencies.append(time.monotonic()-started)

    def finish(self):
        if self.replay_error is not None:raise self.replay_error
        expected=self.recorded if self.recorded is not None else self.responses if self.model is None else None
        if expected is not None and len(self.calls)!=len(expected):
            raise ReplayMismatch('Unused responses remain; execution no longer matches the recording or fixture.')
