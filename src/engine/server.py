"""Loopback HTTP API for the independent processing runtime."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import threading
from urllib.parse import urlsplit,parse_qs

from engine.audio_translation.sessions import APIError, SessionStore, MAX_SECONDS
from engine.contracts import PROFILES
from engine.audio_translation.history.store import HistoryError
from engine.context.subtitles.http import SubtitleError
from engine import VERSION
from engine.shared.catalog_policy import SUPPORTED
from engine.shared.connection import peer_closed

def reject_nonfinite_json(value):
    raise ValueError('Nonfinite JSON number')

def create_server(store, token, port=0):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass

        def send(self, code, data):
            body=json.dumps(data,ensure_ascii=False,allow_nan=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type","application/json; charset=utf-8")
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.end_headers()
            if self.command != "HEAD":
                try: self.wfile.write(body)
                except (OSError,ConnectionError): pass

        def permitted(self):
            origin=f"http://127.0.0.1:{self.server.server_port}"
            return self.headers.get("Host")==origin[7:] and self.headers.get("Origin") in (None,origin)

        def selectors(self, query, allowed):
            values=parse_qs(query,keep_blank_values=True)
            if set(values)-set(allowed) or any(len(v)!=1 for v in values.values()):
                raise APIError("Неверный выбор истории.",422,"invalid_selector")
            result={k:v[0] for k,v in values.items()}
            if "generation" in result:
                if not re.fullmatch(r"[1-9][0-9]{0,18}",result["generation"]) or int(result["generation"])>=2**63:
                    raise APIError("Неверное поколение.",422,"invalid_selector")
                result["generation"]=int(result["generation"])
            if "revision_id" in result and not re.fullmatch(r"[a-f0-9]{32}",result["revision_id"]):
                raise APIError("Неверная версия.",422,"invalid_selector")
            return result

        def invoke(self, body=None):
            route=urlsplit(self.path)
            parts=route.path.strip("/").split("/")
            try:
                if not self.permitted(): raise APIError("Доступ запрещён.",403,"forbidden")
                if len(parts)==6 and parts[:3]==["api","v1","sessions"] and parts[4]=="archive" and self.command in ("GET","HEAD"):
                    query=self.selectors(route.query,{"key"})
                    path,cancelled=store.archived_media(parts[3],parts[5],query.get("key",""))
                    return self.serve_wave(path,cancelled)
                audio=len(parts)==6 and parts[:3]==["api","v1","sessions"] and parts[4]=="clips"
                if audio and self.command in ("GET","HEAD"):
                    query=parse_qs(route.query)
                    path,cancelled=store.media(parts[3],query.get("key",[""])[0],query.get("artifact_id",[""])[0],parts[5])
                    return self.serve_wave(path,cancelled)
                if len(parts)==6 and parts[:3]==["api","v1","sessions"] and parts[4] in {"audio","original"} and self.command in ("GET","HEAD"):
                    query=parse_qs(route.query)
                    generation=int(parts[5]) if parts[5].isdigit() else -1
                    path,cancelled=store.audio(parts[3],query.get("key",[""])[0],generation,original=parts[4]=="original")
                    if hasattr(path,"read"): return self.serve_stream(path,cancelled)
                    return self.serve_wave(path,cancelled)
                if not secrets.compare_digest(self.headers.get("X-Kadr-Token",""),token):
                    raise APIError("Доступ запрещён.",403,"forbidden")
                if parts[:3]==['api','v1','subtitles']:
                    from engine.context.subtitles.routes import handle
                    code,value=handle(store.subtitles,self.command,parts[3:],route.query,body)
                    return self.send(code,value)
                if self.command=="GET" and route.path=="/api/v1/capabilities":
                    return self.send(200,dict(application="kadr-engine",version=VERSION,max_interval_s=MAX_SECONDS,
                                              open_replicas=True,
                                              subtitles=True,subtitle_formats=['srt','vtt','ass','ssa'],embedded_text_subtitles=True,subtitle_catalogs=SUPPORTED,
                                              allowed_subtitle_catalogs=store.subtitles.catalogs.allowed,
                                              stages=["recognition","translation","synthesis","mix"],source_kinds=["file","torrserver","pcm_stream"],continuous_playback=True,persistent_history=True,trace=True,orchestration="langgraph",profiles=PROFILES,archive_audio=True,source_analysis=True,recording=["save_text","save_inputs","save_stage_audio"]))
                if self.command=="POST" and route.path=="/api/v1/history/delete" and not route.query:
                    return self.send(200,store.delete_history(body))
                if self.command=="POST" and route.path=="/api/v1/profiles/resolve":
                    from engine.audio_translation.profiles import resolve
                    return self.send(200,resolve(store,body))
                if self.command=="GET" and route.path=="/api/v1/workflows":
                    from engine.audio_translation.workflows import topology
                    return self.send(200,topology())
                if self.command=="POST" and route.path=="/api/v1/shutdown":
                    self.send(200,dict(message="Движок завершается."))
                    threading.Thread(target=self.server.shutdown,daemon=True).start()
                    return
                if parts[:3]!=["api","v1","sessions"]: raise APIError("Метод не найден.",404)
                if len(parts)==3 and self.command=="GET":
                    return self.send(200,store.sessions(self.selectors(route.query,{"client","mode","state","archive_status","source_label","started_from","started_before","limit","cursor"})))
                if len(parts)==3 and self.command=="POST":
                    return self.send(201,store.create(body,key=self.headers.get("Idempotency-Key"),expected_current=self.headers.get("If-Kadr-Session")))
                if len(parts)<4: raise APIError("Метод не найден.",404)
                session=parts[3]
                if len(parts)==4 and self.command=="GET":
                    return self.send(200,store.snapshot(session,**self.selectors(route.query,{"generation"})))
                if len(parts)==5 and parts[4]=="utterances" and self.command=="GET":
                    return self.send(200,store.utterances(session,**self.selectors(route.query,{"generation"})))
                if len(parts)==6 and parts[4]=="utterances" and self.command=="GET":
                    return self.send(200,store.utterance(session,parts[5],**self.selectors(route.query,{"generation","revision_id"})))
                if len(parts)==5 and parts[4]=="artifacts" and self.command=="GET":
                    return self.send(200,store.artifacts(session,self.selectors(route.query,{"generation","utterance_id","revision_id"})))
                if len(parts)==5 and parts[4]=="trace" and self.command=="GET":
                    return self.send(200,store.trace(session,self.selectors(route.query,{"generation","utterance_id","revision_id","from_s","to_s","limit","cursor"})))
                if len(parts)==5 and parts[4]=="diagnostics" and self.command=="GET":
                    return self.send(200,store.diagnostics(session,**self.selectors(route.query,{"generation"})))
                if len(parts)==5 and parts[4]=="process" and self.command=="POST":
                    return self.send(202,store.process(session,body))
                if len(parts)==5 and parts[4]=="playback" and self.command=="PATCH":
                    return self.send(200,store.playback(session,body))
                if len(parts)==5 and parts[4]=="close" and self.command=="POST":
                    return self.send(200,store.cancel(session))
                raise APIError("Метод ещё не реализован.",404,"unsupported_operation")
            except (APIError,HistoryError,SubtitleError) as error:
                self.send(error.status,dict(error=dict(code=error.code,message=str(error))))
            except OSError:
                self.send(404,dict(error=dict(code="artifact_not_found",message="Запись больше недоступна.")))
            except (TypeError,KeyError,ValueError):
                self.send(422,dict(error=dict(code="invalid_request",message="Неверные параметры запроса.")))

        def do_GET(self): self.invoke()
        def do_HEAD(self): self.invoke()

        def do_POST(self):
            self.connection.settimeout(5)
            try:
                length=int(self.headers.get("Content-Length","0"))
                if not 0<length<=65536: raise ValueError()
                raw=self.rfile.read(length)
                if len(raw)!=length or self.headers.get("Content-Type","").split(";")[0]!="application/json": raise ValueError()
                body=json.loads(raw,parse_constant=reject_nonfinite_json)
                if not isinstance(body,dict): raise ValueError()
            except (OSError,ValueError):
                return self.send(400,dict(error=dict(code="invalid_json",message="Требуется ограниченный JSON-запрос.")))
            self.invoke(body)

        def do_PATCH(self): self.do_POST()

        def serve_stream(self,audio,cancelled):
            size=audio.size;start,end,code=0,size-1,200
            interval=self.headers.get('Range') if self.command=='GET' else None
            if interval:
                match=re.fullmatch(r'bytes=(\d*)-(\d*)',interval) if len(interval)<128 else None
                valid=bool(match and (match[1] or match[2]))
                if valid:
                    if match[1]:start=int(match[1]);end=min(int(match[2]),size-1) if match[2] else size-1
                    else:start=max(0,size-int(match[2]))
                    valid=0<=start<=end<size
                if not valid:
                    self.send_response(416);self.send_header('Content-Range',f'bytes */{size}')
                    self.send_header('Content-Length','0');self.end_headers();return
                code=206
            self.send_response(code);self.send_header('Content-Type','audio/wav')
            self.send_header('Content-Length',str(end-start+1));self.send_header('Accept-Ranges','bytes')
            self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
            if code==206:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
            self.end_headers()
            if self.command=='HEAD':return
            try:
                while start<=end and not cancelled.is_set():
                    chunk=audio.read(start,min(65536,end-start+1),disconnected=lambda:peer_closed(self.connection))
                    if not chunk:break
                    self.wfile.write(chunk);self.wfile.flush();start+=len(chunk)
            except (OSError,ConnectionError):pass

        def serve_wave(self,path,cancelled):
            with path.open("rb") as stream:
                size=os.fstat(stream.fileno()).st_size
                start,end,code=0,size-1,200
                interval=self.headers.get("Range") if self.command=="GET" else None
                if interval:
                    match=re.fullmatch(r"bytes=(\d*)-(\d*)",interval) if len(interval)<128 else None
                    valid=bool(match and (match[1] or match[2]))
                    if valid:
                        if match[1]:
                            start=int(match[1]); end=min(int(match[2]),size-1) if match[2] else size-1
                        else: start=max(0,size-int(match[2]))
                        valid=0<=start<=end<size
                    if not valid:
                        self.send_response(416)
                        self.send_header("Content-Range",f"bytes */{size}")
                        self.send_header("Content-Length","0")
                        self.end_headers()
                        return
                    code=206
                self.send_response(code)
                self.send_header("Content-Type","audio/wav")
                self.send_header("Content-Length",str(end-start+1))
                self.send_header("Accept-Ranges","bytes")
                self.send_header("Cache-Control","no-store")
                self.send_header("X-Content-Type-Options","nosniff")
                if code==206: self.send_header("Content-Range",f"bytes {start}-{end}/{size}")
                self.end_headers()
                if self.command=="HEAD": return
                stream.seek(start)
                remaining=end-start+1
                try:
                    while remaining and not cancelled.is_set():
                        chunk=stream.read(min(65536,remaining))
                        if not chunk: break
                        self.wfile.write(chunk)
                        remaining-=len(chunk)
                except (OSError,ConnectionError): pass
    return ThreadingHTTPServer(("127.0.0.1",port),Handler)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--data-dir",type=Path,required=True)
    parser.add_argument("--components",type=Path,required=True)
    parser.add_argument("--voice-bank",type=Path)
    parser.add_argument("--model-assets-json",type=json.loads)
    parser.add_argument("--llm-model")
    parser.add_argument("--subtitle-catalog",action="append",choices=SUPPORTED,default=[])
    parser.add_argument("--instance-id",default=secrets.token_hex(16))
    parser.add_argument("--job-name")
    args=parser.parse_args()
    from engine.shared.ownership import ProcessGroup, join_group
    lifetime_group=ProcessGroup(args.instance_id) if not args.job_name else None
    job_name=args.job_name or lifetime_group.name
    join_group(job_name)
    args.data_dir.mkdir(parents=True,exist_ok=True)
    from engine.pipeline import LocalPipeline
    pipeline=LocalPipeline(args.components,args.voice_bank,runtime_directory=args.data_dir/"runtime",model_assets=args.model_assets_json,
                           llm_model=args.llm_model,allowed_subtitle_catalogs=args.subtitle_catalog)
    store=SessionStore(args.data_dir/"sessions",pipeline,instance_id=args.instance_id)
    token=secrets.token_urlsafe(32)
    server=create_server(store,token)
    session_file=args.data_dir/"engine-session.json"
    session_file.write_text(json.dumps(dict(application="kadr-engine",instance_id=args.instance_id,job_name=job_name,url=f"http://127.0.0.1:{server.server_port}",token=token,pid=os.getpid())),encoding="utf-8")
    try: server.serve_forever(poll_interval=.2)
    finally:
        store.close()
        server.server_close()
        session_file.unlink(missing_ok=True)


if __name__=="__main__": main()
