"""Lab-side client for the independently running local engine."""
import copy
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time
from engine.shared.ownership import ProcessGroup
from engine.shared.catalog_policy import catalog_ids
from engine.shared.connection import peer_closed
from engine.shared.model_paths import model_paths
import socket
from urllib.parse import urlencode, quote
from urllib.error import HTTPError, URLError
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None


def default_profile():
    return dict(id='ru-single-voice-react', version='5')


class EngineClient:
    def __init__(self, directory, root):
        self.directory,self.root=Path(directory),Path(root)
        self.lock=threading.RLock()
        self.child=None
        self.group=None
        self.connection=None
        self.current=None
        self.source_id=None
        self.log=None
        self.opener=build_opener(ProxyHandler({}),NoRedirect())

    def configuration(self):
        config_file=self.root/"engine-runtime.json"
        if not config_file.is_file():
            raise ValueError("Движок не настроен. Установите его или укажите пути в engine-runtime.json.")
        config=json.loads(config_file.read_text(encoding="utf-8-sig"))
        if not isinstance(config,dict) or not config.get("python") or not config.get("components"):
            raise ValueError("Движок не настроен. Установите компонент аудиоперевода.")
        for key in ("python","components","ollama_dir"):
            path=config.get(key)
            if path is not None:
                if not isinstance(path,str) or not path.strip():
                    raise ValueError(f"Проверьте путь {key} в engine-runtime.json.")
                config[key]=str((self.root/path).absolute())
        assets=config.get("model_assets",{})
        if not isinstance(assets,dict):
            raise ValueError("Проверьте model_assets в engine-runtime.json.")
        asr=assets.get("asr",model_paths(config["components"])["asr"])
        if (not Path(config["python"]).is_file() or not isinstance(asr,str)
                or not asr.strip() or not (self.root/asr).is_dir()):
            raise ValueError("Не найдено окружение движка или модель распознавания. Проверьте engine-runtime.json.")
        config['allowed_subtitle_catalogs']=catalog_ids(config.get('allowed_subtitle_catalogs',[]))
        # A trial applies only to engines launched by this instance of the lab.
        trial=os.environ.get('KADR_LAB_LLM_MODEL','').strip()
        if trial:
            config['llm_model']=trial
        return config

    def ensure(self):
        if self.connection:
            if self.child and self.child.poll() is not None:
                self.connection=None
                raise ValueError("Процесс движка завершился. Повторите запуск обработки.")
            return
        config=self.configuration()
        self.directory.mkdir(parents=True,exist_ok=True)
        descriptor=self.directory/"engine-session.json"
        if descriptor.exists():
            try:
                saved=json.loads(descriptor.read_text(encoding="utf-8"))
                self.connection=saved
                capabilities=self.request("GET","/api/v1/capabilities")
                if (capabilities["application"]=="kadr-engine" and
                        capabilities.get("allowed_subtitle_catalogs")==config["allowed_subtitle_catalogs"]):
                    self.group=ProcessGroup(name=saved["job_name"])
                    return
                self.connection=None
            except (OSError,ValueError,KeyError):
                self.connection=None
        self.log=(self.directory/"engine.log").open("ab")
        instance_id=secrets.token_hex(16)
        self.group=ProcessGroup(instance_id)
        command=[config["python"],"-B","-X","utf8","-m","engine.server",
                 "--components",config["components"],"--data-dir",str(self.directory),"--instance-id",instance_id,"--job-name",self.group.name]
        if config.get("voice_bank"): command.extend(["--voice-bank",config["voice_bank"]])
        if config.get("llm_model"): command.extend(["--llm-model",config["llm_model"]])
        for name in config["allowed_subtitle_catalogs"]:command.extend(["--subtitle-catalog",name])
        if config.get("model_assets"):command.extend(["--model-assets-json",json.dumps(config["model_assets"],allow_nan=False)])
        environment=dict(os.environ,PYTHONUTF8="1",OLLAMA_MODELS=str(Path(config["components"])/"ollama"))
        if config.get("ollama_dir"):
            environment["KADR_OLLAMA_DIR"]=config["ollama_dir"]
        self.child=subprocess.Popen(command,cwd=self.root,stdin=subprocess.DEVNULL,stdout=self.log,stderr=self.log,
                                      env=environment,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        for _ in range(100):
            if self.child.poll() is not None: break
            if descriptor.exists():
                try:
                    saved=json.loads(descriptor.read_text(encoding="utf-8"))
                    if saved.get("instance_id")==instance_id:
                        self.connection=saved
                        return
                except (OSError,ValueError,KeyError): pass
            time.sleep(.1)
        self.close()
        raise ValueError("Не удалось запустить движок. Проверьте локальный журнал engine.log.")

    def request(self, method, path, body=None, *, idempotency_key=None, connection=None, timeout=8,expected_session=None):
        connection=connection if connection is not None else self.connection
        if not connection: raise ValueError("Движок ещё не запущен.")
        headers={"X-Kadr-Token":connection["token"]}
        if idempotency_key is not None:headers['Idempotency-Key']=idempotency_key
        if expected_session is not None:headers['If-Kadr-Session']=expected_session
        data=None
        if body is not None:
            data=json.dumps(body,allow_nan=False).encode("utf-8")
            headers["Content-Type"]="application/json"
        req=Request(connection["url"]+path,data=data,headers=headers,method=method)
        try:
            with self.opener.open(req,timeout=timeout) as response: return json.load(response)
        except HTTPError as error:
            try: message=json.load(error).get("error",{})
            finally: error.close()
            raise ValueError(message.get("message","Движок отклонил запрос.")) from None
        except (OSError,URLError):
            raise ValueError("Связь с движком потеряна. Повторите запуск обработки.") from None

    def public(self, value):
        if isinstance(value,dict): return {k:self.public(v) for k,v in value.items()}
        if isinstance(value,list): return [self.public(v) for v in value]
        if isinstance(value,str) and value.startswith("/api/v1/"): return "/engine"+value
        return value

    @property
    def experiments(self):
        from lab.features.experiments.registry import Registry
        with self.lock:
            if not hasattr(self,'_experiments'):
                self._experiments=Registry(self)
            return self._experiments

    def experiment_create(self, conditions, key):
        return self.experiments.create(conditions,key)

    def experiment_get(self, identifier):
        return self.experiments.get(identifier)

    def experiment_start(self,identifier,expected_session=None):
        return self.experiments.start(identifier,expected_session or self.current or '-')

    def experiment_lookahead(self,sid,value):
        with self.lock:
            if sid!=self.current or sid!=self.experiments.sid:
                raise ValueError('Опыт не является текущим.')
            return self.experiments.annotate(self.state(),value)

    def experiment_list(self, before=None):
        return self.experiments.list(before)

    def _with_access(self, view):
        if hasattr(self,'_experiments') or (self.directory.parent/'lab-experiments/runs.sqlite3').exists():
            return self.experiments.annotate(view)
        return view

    def subtitle_request(self,action,payload=None):
        if action not in ('catalogs','search','prepare','nearby'):raise ValueError('Неизвестная операция субтитров.')
        with self.lock:
            self.ensure();connection=dict(self.connection)
        return self.request('GET' if action=='catalogs' else 'POST','/api/v1/subtitles/'+action,
                            None if action=='catalogs' else payload,connection=connection,timeout=65)

    def start(self,source,start,end,source_id,expected_signature=None,recording=None,profile=None,subtitles=None,react_v5=None):
        with self.lock:
            self.ensure()
            payload=dict(client="lab",mode="playback",source=dict(kind="file",path=source),
                         profile=profile if profile is not None else default_profile(),range=dict(from_s=start,to_s=end))
            if expected_signature is not None: payload["source"]["expected_signature"]=expected_signature
            if recording is not None:payload["recording"]=recording
            if subtitles is not None:payload['subtitles']=subtitles
            if react_v5 is not None:payload['react_v5']=react_v5
            result=self.request("POST","/api/v1/sessions",payload)
            if hasattr(self,'_experiments'):self.experiments.close()
            self.current=result["session_id"]
            self.source_id=source_id
            return dict(self.public(result),playback_id=source_id)

    def watch(self,source,playback,source_id,expected_signature=None,recording=None,profile=None,subtitles=None,react_v5=None):
        with self.lock:
            self.ensure()
            descriptor=dict(source) if isinstance(source,dict) else dict(kind='file',path=source)
            payload=dict(client='lab',mode='playback',source=descriptor,
                         profile=profile if profile is not None else default_profile(),playback=playback)
            if expected_signature is not None:payload['source']['expected_signature']=expected_signature
            if recording is not None:payload['recording']=recording
            if subtitles is not None:payload['subtitles']=subtitles
            if react_v5 is not None:payload['react_v5']=react_v5
            options={'timeout':38} if descriptor['kind']=='torrserver' else {}
            result=self.request('POST','/api/v1/sessions',payload,**options)
            if hasattr(self,'_experiments'):self.experiments.close()
            self.current=result['session_id'];self.source_id=source_id;self.command_seq=0
            return dict(self.public(result),playback_id=source_id)

    def history_list(self,filters=None):
        if filters is not None and not isinstance(filters,dict):raise ValueError("Неверные фильтры истории.")
        with self.lock:
            self.ensure()
            query=urlencode(filters or {})
            return self.request("GET","/api/v1/sessions"+("?"+query if query else ""))

    def history_delete(self,args):
        if not isinstance(args,dict):raise ValueError("Неверная команда удаления.")
        if set(args)=={"session_id"}:
            self._history_path(args["session_id"])
            ids=[args["session_id"]]
        elif set(args)=={"all_closed"} and args["all_closed"] is True:
            ids=[]
        else:raise ValueError("Выберите сеанс или подтвердите очистку истории.")
        with self.lock:
            # Lab experiments use playback sessions. Their bindings live outside the engine.
            protected=self.experiments.session_ids()
            skipped=0
            if not ids:
                filters={"limit":100}
                while True:
                    page=self.history_list(filters)
                    for row in page["items"]:
                        if row["archive_status"] in ("closed","interrupted"):ids.append(row["session_id"])
                        else:skipped+=1
                    if not page.get("next_cursor"):break
                    filters["cursor"]=page["next_cursor"]
            candidates=[sid for sid in ids if sid not in protected]
            deleted=pending=0
            for start in range(0,len(candidates),100):
                batch=candidates[start:start+100]
                try:
                    self.ensure()
                    result=self.request("POST","/api/v1/history/delete",dict(session_ids=batch),timeout=60)
                except ValueError as error:
                    raise ValueError(
                        f"Очистка остановлена. Удалено сеансов: {deleted} (подтверждено). "
                        f"Не удалось удалить аудиофайлы: {pending}. "
                        f"Результат последней группы не подтверждён ({len(batch)}). "
                        f"Проверьте список перед повтором. {error}"
                    ) from None
                if self.current in result["deleted"]:self.current=self.source_id=None
                deleted+=len(result["deleted"])
                pending+=result["cleanup_pending"]
                from lab.features.processing.continuity import remove
                for sid in result["deleted"]:
                    try:remove(self.directory,sid)
                    except OSError:pending+=1
            return dict(deleted=deleted,skipped=skipped+len(ids)-deleted,cleanup_pending=pending)

    def _history_path(self,session_id,generation=None,utterance_id=None,revision_id=None):
        if not isinstance(session_id,str) or not re.fullmatch(r"[a-f0-9]{32}",session_id):
            raise ValueError("Неверный сеанс истории.")
        values={}
        if generation is not None:
            if type(generation) is not int or generation<1:raise ValueError("Неверное поколение.")
            values["generation"]=generation
        path="/api/v1/sessions/"+session_id
        if utterance_id is not None:
            if not isinstance(utterance_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",utterance_id):
                raise ValueError("Неверная реплика истории.")
            path+="/utterances/"+quote(utterance_id,safe="")
        if revision_id is not None:
            if not isinstance(revision_id,str) or not re.fullmatch(r"[a-f0-9]{32}",revision_id):
                raise ValueError("Неверная версия реплики.")
            values["revision_id"]=revision_id
        return path+("?"+urlencode(values) if values else "")

    def history_session(self,session_id,generation=None):
        path=self._history_path(session_id,generation)
        with self.lock:
            self.ensure()
            result=self.request("GET",path)
            # The default engine response is live while its job is in RAM.
            if not result.get("historical") and type(result.get("generation")) is int:
                result=self.request("GET",self._history_path(session_id,result["generation"]))
            return self._with_access(result)

    def history_utterance(self,session_id,utterance_id,generation=None,revision_id=None):
        if utterance_id is None or generation is None:
            raise ValueError("Для исторической карточки нужны реплика и поколение.")
        path=self._history_path(session_id,generation,utterance_id,revision_id)
        with self.lock:
            self.ensure()
            return self.request("GET",path)

    def history_artifacts(self,session_id,filters=None):
        path=self._history_path(session_id)
        if filters is not None and not isinstance(filters,dict):raise ValueError("Неверные фильтры звука.")
        with self.lock:
            self.ensure()
            query=urlencode(filters or {})
            return self.public(self.request("GET",path+"/artifacts"+("?"+query if query else "")))

    def workflows(self):
        with self.lock:
            self.ensure()
            return self.request("GET","/api/v1/workflows")

    def history_trace(self,session_id,filters=None):
        path=self._history_path(session_id)
        if filters is not None and not isinstance(filters,dict):raise ValueError("Неверные фильтры трассы.")
        with self.lock:
            self.ensure()
            query=urlencode(filters or {})
            return self.request("GET",path+"/trace"+("?"+query if query else ""))

    def playback(self,values,source_id=None):
        with self.lock:
            if not self.current:raise ValueError('Сначала включите непрерывную озвучку.')
            if source_id is not None and self.source_id!=source_id:raise ValueError('Сеанс просмотра изменился.')
            self.command_seq=getattr(self,'command_seq',0)+1
            body=dict(values,command_seq=self.command_seq)
            waiting=body.pop('waiting_for_mix',False) is True
            result=self.request('PATCH','/api/v1/sessions/'+self.current+'/playback',body)
            if hasattr(self,'_experiments') and self.experiments.sid==self.current:
                result=self.experiments.annotate(result,waiting=waiting)
                if result.get('waiting_reason')=='insufficient_lookahead':
                    self.request('POST','/api/v1/sessions/'+self.current+'/close',{})
                    self.experiments.close()
            return dict(self.public(result),playback_id=self.source_id)

    def state(self):
        with self.lock:
            if not self.current: return dict(state="idle",stage=None,utterances=[],outputs={},message="Откройте видео и запустите просмотр с переводом.")
            result=self.request("GET","/api/v1/sessions/"+self.current)
            return dict(self.public(self._with_access(result)),playback_id=self.source_id)

    def process(self,stage,utterance_id=None):
        with self.lock:
            if not self.current: raise ValueError("Сначала выполните распознавание.")
            body=dict(stage=stage)
            if utterance_id is not None: body["utterance_id"]=utterance_id
            result=self.request("POST","/api/v1/sessions/"+self.current+"/process",body)
            return dict(self.public(self._with_access(result)),playback_id=self.source_id)

    def cancel(self,source_id=None):
        with self.lock:
            if source_id is not None and self.source_id!=source_id: return
            if self.current and self.connection:
                try: self.request("POST","/api/v1/sessions/"+self.current+"/close",{})
                except ValueError: pass
            if hasattr(self,'_experiments'):self.experiments.close()
            self.current=self.source_id=None

    def serve(self,handler):
        origin=f"http://127.0.0.1:{handler.server.server_port}"
        if handler.headers.get("Origin") not in (None,origin):
            return handler.send(403,dict(error="Доступ запрещён."))
        path=handler.path[len("/engine"):]
        if not self.connection or not re.fullmatch(r"/api/v1/sessions/[a-f0-9]{32}/(?:clips/[a-z_]+|archive/[a-f0-9]{32}|(?:audio|original)/[1-9][0-9]*)\?[^#]{1,512}",path):
            return handler.send(404,dict(error="Запись не найдена."))
        headers={"X-Kadr-Token":self.connection["token"]}
        if handler.headers.get("Range"): headers["Range"]=handler.headers["Range"]
        request=Request(self.connection["url"]+path,headers=headers,method=handler.command)
        try:
            response=self.opener.open(request,timeout=None)
        except HTTPError as error:
            with error:
                headers={name:error.headers[name] for name in ("Content-Range","Accept-Ranges") if name in error.headers}
                return handler.send(error.code,dict(error="Запись недоступна или сеанс закрыт."),headers=headers)
        except OSError:
            return handler.send(502,dict(error="Движок недоступен."))
        with response:
            handler.send_response(response.status)
            for name in ("Content-Type","Content-Length","Content-Range","Accept-Ranges"):
                if name in response.headers: handler.send_header(name,response.headers[name])
            handler.send_header("Cache-Control","no-store")
            handler.send_header("X-Content-Type-Options","nosniff")
            handler.send_header("Referrer-Policy","no-referrer")
            handler.send_header("Cross-Origin-Resource-Policy","same-origin")
            handler.end_headers()
            if handler.command=="HEAD": return
            finished=threading.Event()
            remote=getattr(getattr(response.fp,'raw',None),'_sock',None)
            def watch_connection():
                while not finished.wait(.1):
                    if peer_closed(handler.connection):
                        if remote:
                            try:remote.shutdown(socket.SHUT_RDWR)
                            except OSError:pass
                        return
            watcher=threading.Thread(target=watch_connection,daemon=True)
            watcher.start()
            try:
                while True:
                    chunk=response.read1(65536)
                    if not chunk: break
                    handler.wfile.write(chunk)
            except (OSError,ConnectionError): pass
            finally:finished.set();watcher.join(timeout=.3)

    def close(self, wait_seconds=25):
        with self.lock:
            try:
                self.cancel()
                if self.connection:
                    try: self.request("POST","/api/v1/shutdown",{})
                    except ValueError: pass
                if self.child:
                    try: self.child.wait(timeout=wait_seconds)
                    except subprocess.TimeoutExpired:
                        if self.group: self.group.terminate()
                        else: self.child.terminate()
                        try: self.child.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            self.child.kill()
                            self.child.wait(timeout=5)
            finally:
                if self.group: self.group.close(); self.group=None
                self.child=self.connection=None
                if self.log: self.log.close(); self.log=None
