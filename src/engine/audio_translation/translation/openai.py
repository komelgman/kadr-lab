"""OpenAI text model adapter with the same structured-call interface as local inference."""
from contextlib import nullcontext
import json
import os
import queue
import threading
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request,build_opener,ProxyHandler
from engine.audio_translation.history.trace import Capture
from engine.audio_translation.model_io import decode_response, encode_request
from engine.audio_translation.translation.provider import Translator
from engine.audio_translation.translation.transport import NoRedirect


class OpenAITranslator(Translator):
    def __init__(self,*,check,model='gpt-6-luna'):
        if not isinstance(model,str) or not model:raise ValueError('Invalid model ID.')
        self.model_id=model;self.check=check
        self.process=SimpleNamespace(poll=lambda:None,pid=None)
        self.trace=None;self.trace_map={};self.trace_kind='llm.chat';self.measurements=None
        self._flight=threading.BoundedSemaphore(1)

    def _chat(self,system,data,schema):
        from engine.shared.measurements import measuring
        from engine.context.subtitles.prompt import pack
        credential=os.environ.get('OPENAI_API_KEY','')
        if not credential.strip():raise ValueError('OpenAI API credential is not configured.')
        system,data=pack(system,data)
        payload=dict(model=self.model_id,stream=False,temperature=0,reasoning_effort='none',max_completion_tokens=1800,
            response_format=dict(type='json_schema',json_schema=dict(name='kadr_result',strict=True,schema=schema)),
            messages=[dict(role='system',content=system),dict(role='user',content=json.dumps(data,ensure_ascii=False,allow_nan=False))])
        ids=[self.trace_map.get(str(row.get('id'))) for row in data.get('lines',data.get('targets',[])) if isinstance(row,dict)]
        ids=[ident for ident in ids if ident]
        context=self.trace.operation(self.trace_kind,'translation',ids,input=payload,instructions=system) if self.trace else nullcontext(Capture())
        results=queue.Queue(maxsize=1)
        def request():
            try:
                req=Request('https://api.openai.com/v1/chat/completions',data=encode_request(payload),
                    headers={'Content-Type':'application/json','Authorization':'Bearer '+credential})
                with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=90) as response:
                    raw=response.read(2*1024*1024+1)
                if len(raw)>2*1024*1024:raise ValueError('OpenAI response is too large.')
                results.put((True,raw))
            except HTTPError as error:results.put((False,ValueError('OpenAI API HTTP '+str(error.code))))
            except BaseException as error:results.put((False,error))
            finally:self._flight.release()
        with context as operation,measuring(self.measurements,self.trace_kind,operation):
            self.check()
            while not self._flight.acquire(timeout=.1):self.check()
            threading.Thread(target=request,daemon=True).start()
            while True:
                self.check()
                try:ok,value=results.get(timeout=.1)
                except queue.Empty:continue
                self.check()
                if not ok:raise value
                operation.raw=value.decode('utf8')
                envelope=decode_response(operation.raw);operation.usage=envelope.get('usage')
                choices=envelope.get('choices')
                if not isinstance(choices,list) or not choices or not isinstance(choices[0],dict):raise ValueError('OpenAI response has no choice.')
                choice=choices[0];message=choice.get('message')
                if choice.get('finish_reason')!='stop' or not isinstance(message,dict) or not isinstance(message.get('content'),str):
                    raise ValueError('OpenAI response is incomplete or refused.')
                result=decode_response(message['content'])
                if not isinstance(result,dict):raise ValueError('OpenAI response is not a JSON object.')
                operation.result=result
                return result

    def resident_chat(self,system,data,schema):return self._chat(system,data,schema)
    def preload(self):pass
    def close(self):pass
