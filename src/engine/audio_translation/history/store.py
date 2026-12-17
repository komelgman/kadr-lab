"""Local, model-independent archive. Live playback never reads state from it."""
import base64
import copy
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import uuid
from engine import VERSION

SCHEMA_VERSION = 7

class HistoryError(ValueError):
    def __init__(self, message, status=422, code="invalid_selector"):
        super().__init__(message)
        self.status, self.code = status, code

def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")

def packed(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)

def recording_options(value=None):
    if value is None:value={}
    if not isinstance(value,dict) or set(value)-{"save_text","save_inputs","save_stage_audio"}:
        raise HistoryError("Неверные настройки записи.",code="invalid_recording")
    result=dict(save_text=False,save_inputs=False,save_stage_audio=[])
    result.update(copy.deepcopy(value))
    if type(result["save_text"]) is not bool or type(result["save_inputs"]) is not bool or not isinstance(result["save_stage_audio"],list):
        raise HistoryError("Неверные настройки записи.",code="invalid_recording")
    if result["save_inputs"] and not result["save_text"]:
        raise HistoryError("Для записи входов модели разрешите сохранение текстов.",code="invalid_recording")
    from engine.audio_translation.history.audio import STAGES
    if any(not isinstance(v,str) or v not in STAGES for v in result["save_stage_audio"]) or len(set(result["save_stage_audio"]))!=len(result["save_stage_audio"]):
        raise HistoryError("Неверные звуковые этапы записи.",code="invalid_recording")
    return result

def archive_gate(step,actions):
    def numeric(values,keys):
        if not isinstance(values,dict):return {}
        return {k:values[k] for k in keys if k in values and (values[k] is None or
                type(values[k]) in (int,float) and math.isfinite(values[k]))}
    result=dict(budget=numeric(step.get('budget'),('lead_s','due_s','pending','busy_s','delivery_s',
                                                    'translate_s','tts_s','available_s')),tools={})
    if isinstance(step.get('allowed'),list):
        result['allowed']=[a for a in step['allowed'] if isinstance(a,str) and a in actions]
    if isinstance(step.get('tools'),dict):
        for name,price in step['tools'].items():
            if name in actions and isinstance(price,dict) and price.get('reason') in (
                    'admitted','unknown_cost','no_ready_audio','insufficient_time'):
                result['tools'][name]=dict(numeric(price,('reserve_s','reason_s','tool_s','remaining_s')),
                                           reason=price['reason'])
    return result


def archive_reasoning(value):
    """Persist timings and controlled codes, never model text or questions."""
    actions={'admission','reason','assemble','reconcile','extract_facts','wait_context','translate','check_translation','evaluator_optimizer','finish','scene_boundary'}
    statuses={'completed','waiting','failed','skipped'}
    result={k:value[k] for k in ('status','uncertain') if k in value and
            (k!='status' or value[k] in ('finished','waiting_phrase','waiting_context','failed')) and
            (k!='uncertain' or type(value[k]) is bool)}
    result['source_ids']=[s for s in value.get('source_ids',[]) if isinstance(s,str) and re.fullmatch(r'[a-zA-Z0-9_.:-]{1,160}',s)]
    result['steps']=[]
    for step in value.get('steps',[]):
        if not isinstance(step,dict) or step.get('action') not in actions or step.get('status') not in statuses:continue
        item=dict(action=step['action'],status=step['status'])
        if step['action']=='admission':
            item.update(archive_gate(step,actions))
        if step.get('query') in ('participant_roles','reply_roles','cut','check'):item['query']=step['query']
        menu=step.get('allowed')
        if (isinstance(menu,list) and 1<=len(menu)<=3 and
                all(isinstance(k,str) and k in actions for k in menu) and
                type(step.get('choice')) is int and 1<=step['choice']<=len(menu)):
            item.update(choice=step['choice'],allowed=list(menu))
        duration=step.get('duration_s')
        if type(duration) in (int,float) and math.isfinite(duration) and duration>=0:item['duration_s']=duration
        for key in ('reason','error','action_selected','review_status','phase','trigger'):
            code=step.get(key)
            if isinstance(code,str) and re.fullmatch(r'[a-zA-Z0-9_.-]{1,64}',code):item[key]=code
        if isinstance(step.get('subtitle_languages'),list):
            item['subtitle_languages']=[code for code in step['subtitle_languages'][:32]
                                        if isinstance(code,str) and re.fullmatch(r'[a-z]{2,3}(?:-[A-Z]{2})?',code)]
        for key in ('recheck','late','direct','voice_supplied','facts_supplied','dialogue_supplied','focused','subtitle_event_disagreement'):
            if type(step.get(key)) is bool:item[key]=step[key]
        if step.get('deadline_kind')=='target':item['deadline_kind']='target'
        if step.get('answer_status') in ('unverified','unavailable','supported','conflict'):
            item['answer_status']=step['answer_status']
        omitted=step.get('context_omitted')
        if isinstance(omitted,dict):
            item['context_omitted']={k:omitted[k] for k in ('subtitles_omitted','observations_omitted','facts_omitted')
                                     if type(omitted.get(k)) is int and 0<=omitted[k]<=100000}
        if isinstance(step.get('fields'),list):item['fields']=[f for f in step['fields'] if f in ('speaker_gender','addressee_id','addressee_gender','referents')]
        result['steps'].append(item)
    return result

def archive_view(view, save_text):
    """Allowlist persistence; credentials and live playback URLs have no archive role."""
    keys=("session_id","generation","revision","state","stage","range","source_duration_s",
          "source_name","language","audio_stream_index","audio_streams","continuous","playback",
          "ready_from_s","ready_until_s","audio_start_s","mixed_utterances","completed_stages","experiment","execution_environment")
    result={k:copy.deepcopy(view[k]) for k in keys if k in view}
    if isinstance(view.get('scheduling'),dict):
        result['scheduling']={k:copy.deepcopy(view['scheduling'][k]) for k in ('policy','revision','profile_version','automatic_eo','startup_s','text_lead_s','target_ratio','spend_fraction','prepared_until_s','busy_s','pending') if k in view['scheduling']}
    if isinstance(view.get('subtitles'),dict):
        value=view['subtitles'];metadata=('source_id','sha256','language','provider','offset_s','cue_count','from_s','to_s','format','labelled_cues')+(('label','release') if save_text else ())
        result['subtitles']=dict(mode=value['mode'],access=value['access'],sources=[{k:copy.deepcopy(s[k]) for k in metadata if k in s} for s in value.get('sources',[])])
    if isinstance(view.get('execution_stats'),dict):
        from engine.shared.measurements import archive
        result['execution_stats']=archive(view['execution_stats'])
    if isinstance(view.get('reasoning'),dict):
        from engine.audio_translation.reasoning.contracts import archive_summary
        result['reasoning']=archive_summary(view['reasoning'])
    result["outputs"]={}
    result["message"]={"failed":"Обработка завершилась ошибкой.","cancelled":"Сеанс закрыт.",
        "ready":"Этап завершён.","active":"Состояние просмотра сохранено.",
        "processing":"Сохранён незавершённый этап."}.get(view.get("state"),"Состояние сохранено.")
    result["utterances"]=[]
    text_keys=("original_text","verified_text","translation_initial","translation_ru","translation_contextual","translation_neutral")
    for row in view.get("utterances",[]):
        item={k:copy.deepcopy(row[k]) for k in ("utterance_id","start_s","end_s","status",
                "speaker_id","acoustic_class","grammatical_gender","overlap","vad_coverage","asr_has_text","available_until_s","decision_position_s","synthesis_ready_position_s","published_position_s","addressee_id","addressee_grammatical_gender") if k in row}
        batch=row.get('synthesis_batch')
        if isinstance(batch,dict) and type(batch.get('lines')) is int and batch['lines']>0 and all(
                type(batch.get(k)) in (int,float) and math.isfinite(batch[k]) and batch[k]>=0
                for k in ('media_wait_s','execution_s')):
            item['synthesis_batch']={k:batch[k] for k in ('media_wait_s','execution_s','lines')}
        item.update({k:row.get(k) if save_text else None for k in text_keys})
        if isinstance(row.get('react_v2'),dict):
            state=row['react_v2'];item['react_v2']={k:copy.deepcopy(state[k]) for k in ('status','admission','reason','input_sha256') if k in state}
            item['react_v2']['quotas']={k:v for k,v in state.get('quotas',{}).items() if k in ('context','audio','translate','semantic') and type(v) is int and 0<=v<=2}
            if isinstance(state.get('semantic_action'),dict):
                item['react_v2']['semantic_action']={k:state['semantic_action'][k] for k in ('status','cached','new_evidence') if k in state['semantic_action']}
        for key in ('react_v4','react_v5'):
            if isinstance(row.get(key),dict):item[key]=archive_reasoning(row[key])
        if 'react_v5' in item:
            language=row['react_v5'].get('language')
            if isinstance(language,str) and re.fullmatch('[a-z]{2,3}',language):
                item['react_v5']['language']=language
            state=row['react_v5']
            if isinstance(state.get('addressee_candidates'),list):
                item['react_v5']['addressee_candidates']=[v for v in state['addressee_candidates']
                    if type(v) is int or isinstance(v,str) and re.fullmatch(r'[a-zA-Z0-9_.:-]{1,160}',v)]
            if isinstance(state.get('referents'),list):
                refs=[]
                for ref in state['referents']:
                    if not isinstance(ref,dict) or ref.get('gender') not in ('male','female','neuter'):continue
                    value=dict(gender=ref['gender'])
                    if save_text and isinstance(ref.get('mention'),str):value['mention']=ref['mention']
                    refs.append(value)
                item['react_v5']['referents']=refs
        if isinstance(row.get('clarification_questions'),list):
            item['clarification_questions']=[dict(kind=q['kind'],**({'question':q['question']} if save_text and isinstance(q.get('question'),str) else {}),
                **({'fields':[k for k in q.get('fields',[]) if k in ('speaker_gender','addressee_id','addressee_gender','referents')]} if q['kind']=='semantic' else {}))
                for q in row['clarification_questions'] if isinstance(q,dict) and q.get('kind') in ('audio','context','semantic')]
        if isinstance(row.get('reasoning'),dict):
            from engine.audio_translation.reasoning.contracts import archive_summary
            item['reasoning']=archive_summary(row['reasoning'])
        if isinstance(row.get('continuation'),dict):
            from engine.audio_translation.waiting.contracts import archive
            item['continuation']=archive(row['continuation'],save_text)
        if isinstance(row.get('subtitle_context'),dict):
            from engine.context.subtitles.context import archive
            item['subtitle_context']=archive(row['subtitle_context'],save_text)
        if isinstance(row.get('participant_decision'),dict):
            from engine.audio_translation.participants.contracts import archive_decision
            item['participant_decision']=archive_decision(row['participant_decision'],save_text)
        item["clips"]=[]
        if isinstance(row.get("source_analysis"),dict):
            item["source_analysis"]={k:copy.deepcopy(row["source_analysis"][k]) for k in ("availability","basis","method","acoustic_score","grammar_basis") if k in row["source_analysis"]}
            device=row["source_analysis"].get("diarization_device")
            if device in ('cpu','cuda'):item["source_analysis"]["diarization_device"]=device
            classifier = row["source_analysis"].get("acoustic_classifier")
            if classifier in ('nemotron16', 'audeering'):
                item["source_analysis"]["acoustic_classifier"] = classifier
        if isinstance(row.get("asr"),dict):
            item["asr"]={k:row["asr"][k] for k in ("avg_logprob","no_speech_prob","subtitle_retry") if k in row["asr"]}
        item["text_availability"]="recorded" if save_text else "not_recorded"
        for name,allowed in (
            ("translation_check",("status","method","reason") if save_text else ("status","method")),
            ("synthesis",("model","voice_id","voice_name","reference_sha256","duration_s","sample_rate","seed")),
            ("fit",("tempo","duration_s","slot_end_s"))):
            if isinstance(row.get(name),dict):item[name]={k:copy.deepcopy(row[name][k]) for k in allowed if k in row[name]}
        result["utterances"].append(item)
    return result

SCHEMA = """
CREATE TABLE profile_snapshots(
 id TEXT PRIMARY KEY, config_hash TEXT NOT NULL, engine_version TEXT NOT NULL, config_json TEXT NOT NULL);
CREATE TABLE sessions(
 id TEXT PRIMARY KEY, profile_id TEXT NOT NULL REFERENCES profile_snapshots(id),
 instance_id TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT,
 client TEXT NOT NULL, mode TEXT NOT NULL, source_name TEXT NOT NULL, state TEXT NOT NULL,
 archive_status TEXT NOT NULL CHECK(archive_status IN ('active','closed','interrupted')),
 close_reason TEXT, latest_generation INTEGER NOT NULL DEFAULT 0,
 last_event_seq INTEGER NOT NULL DEFAULT 0, recording_json TEXT NOT NULL, partial INTEGER NOT NULL DEFAULT 0);
CREATE TABLE sources(
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL UNIQUE REFERENCES sessions(id),
 kind TEXT NOT NULL, source_name TEXT NOT NULL, signature_json TEXT NOT NULL,
 signature_kind TEXT NOT NULL, requested_track INTEGER);
CREATE TABLE generations(
 session_id TEXT NOT NULL REFERENCES sessions(id), generation INTEGER NOT NULL,
 source_id TEXT NOT NULL REFERENCES sources(id), audio_stream_index INTEGER,
 start_s REAL NOT NULL, parent_generation INTEGER, reason TEXT NOT NULL,
 started_at TEXT NOT NULL, ended_at TEXT, archive_status TEXT NOT NULL,
 snapshot_json TEXT NOT NULL,
 PRIMARY KEY(session_id,generation),
 FOREIGN KEY(session_id,parent_generation) REFERENCES generations(session_id,generation));
CREATE TABLE utterances(
 session_id TEXT NOT NULL, utterance_id TEXT NOT NULL, origin_generation INTEGER NOT NULL,
 start_s REAL NOT NULL, end_s REAL NOT NULL, source_json TEXT NOT NULL,
 PRIMARY KEY(session_id,utterance_id),
 FOREIGN KEY(session_id,origin_generation) REFERENCES generations(session_id,generation));
CREATE TABLE generation_utterances(
 session_id TEXT NOT NULL, generation INTEGER NOT NULL, utterance_id TEXT NOT NULL,
 current_revision_id TEXT,
 PRIMARY KEY(session_id,generation,utterance_id),
 FOREIGN KEY(session_id,generation) REFERENCES generations(session_id,generation),
 FOREIGN KEY(session_id,utterance_id) REFERENCES utterances(session_id,utterance_id),
 FOREIGN KEY(current_revision_id) REFERENCES replica_revisions(id));
CREATE TABLE replica_revisions(
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL, generation INTEGER NOT NULL,
 utterance_id TEXT NOT NULL, revision_no INTEGER NOT NULL, created_at TEXT NOT NULL,
 content_hash TEXT NOT NULL, data_json TEXT NOT NULL,
 UNIQUE(session_id,utterance_id,revision_no),
 FOREIGN KEY(session_id,generation,utterance_id)
 REFERENCES generation_utterances(session_id,generation,utterance_id));
CREATE TABLE events(
 session_id TEXT NOT NULL REFERENCES sessions(id), event_seq INTEGER NOT NULL,
 generation INTEGER, recorded_at TEXT NOT NULL, stage TEXT, event_kind TEXT NOT NULL,
 state TEXT, reason TEXT,
 PRIMARY KEY(session_id,event_seq),
 FOREIGN KEY(session_id,generation) REFERENCES generations(session_id,generation));
CREATE INDEX session_order ON sessions(started_at DESC,id DESC);
CREATE INDEX revision_lookup ON replica_revisions(session_id,utterance_id,revision_no DESC);
"""

BASE_SCHEMA=SCHEMA
from engine.audio_translation.history.trace import SCHEMA as TRACE_SCHEMA, TraceStore
SCHEMA+=TRACE_SCHEMA
SCHEMA_2=SCHEMA
from engine.audio_translation.history.audio import SCHEMA as AUDIO_SCHEMA, AudioArchive
SCHEMA+=AUDIO_SCHEMA
SCHEMA_3=SCHEMA
from engine.audio_translation.history.trace import CONTEXT_SCHEMA
SCHEMA+=CONTEXT_SCHEMA
SCHEMA_4=SCHEMA
from engine.audio_translation.experiments.store import SCHEMA as EXPERIMENT_SCHEMA
SCHEMA+=EXPERIMENT_SCHEMA
SCHEMA_5=SCHEMA
from engine.audio_translation.experiments.store import EXECUTION_SCHEMA
SCHEMA+=EXECUTION_SCHEMA
SCHEMA_6=SCHEMA
from engine.audio_translation.history.trace import WINDOW_SCHEMA
SCHEMA+=WINDOW_SCHEMA

def known_schema(connection,schema=SCHEMA):
    """Validate before changing journal mode or attempting owner recovery."""
    expected=sqlite3.connect(":memory:")
    try:
        expected.executescript(schema)
        def declarations(db):
            query="SELECT type,name,tbl_name,sql FROM sqlite_master WHERE type IN ('table','index') AND name NOT LIKE 'sqlite_%'"
            def tokens(sql):
                return [t if t.startswith(('"',"'")) else t.lower() for t in re.findall(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|\w+|[^\s]",sql or '')]
            return {(r[0],r[1]):(r[2],tokens(r[3])) for r in db.execute(query)}
        if declarations(connection)!=declarations(expected):return False
        query="SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        names={r[0] for r in expected.execute(query)}
        if names!={r[0] for r in connection.execute(query)}:return False
        for name in names:
            def indexes(db):
                result=[]
                for row in db.execute(f'PRAGMA index_list("{name}")'):
                    index_name=row[1].replace('"','""')
                    result.append((row[1],row[2],row[3],row[4],[tuple(r) for r in db.execute(f'PRAGMA index_xinfo("{index_name}")')]))
                return sorted(result)
            if indexes(connection)!=indexes(expected):return False
            for pragma in ("table_info","foreign_key_list"):
                statement=f'PRAGMA {pragma}("{name}")'
                if [tuple(r) for r in connection.execute(statement)]!=[tuple(r) for r in expected.execute(statement)]:return False
        return True
    finally:expected.close()

class HistoryStore:
    def __init__(self, directory, instance_id=None):
        self.directory=Path(directory).resolve()
        self.instance_id=instance_id or uuid.uuid4().hex
        self.lock=threading.RLock()
        self.connection=None
        self.owner=None
        self.locked=False
        try:
            self.directory.mkdir(parents=True,exist_ok=True)
            self.owner=(self.directory/"owner.lock").open("a+b")
            if self.owner.seek(0,2)==0:self.owner.write(b"0");self.owner.flush()
            self.owner.seek(0)
            try:
                if os.name=="nt":
                    import msvcrt
                    msvcrt.locking(self.owner.fileno(),msvcrt.LK_NBLCK,1)
                else:
                    import fcntl
                    fcntl.flock(self.owner.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:
                raise HistoryError("История уже открыта другим движком.",503,"history_in_use") from None
            self.locked=True
            self.connection=sqlite3.connect(self.directory/"history.sqlite3",timeout=5,isolation_level=None,check_same_thread=False)
            self.connection.row_factory=sqlite3.Row
            version=self.connection.execute("PRAGMA user_version").fetchone()[0]
            if version>SCHEMA_VERSION:
                raise HistoryError("История создана более новой версией движка.",503,"history_schema_newer")
            if version not in (0,1,2,3,4,5,6,SCHEMA_VERSION):
                raise HistoryError("Версия истории не поддерживается.",503,"history_schema_unsupported")
            if version==0 and self.connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone():
                raise HistoryError("Неизвестная схема истории.",503,"history_schema_unsupported")
            if version and not known_schema(self.connection,{1:BASE_SCHEMA,2:SCHEMA_2,3:SCHEMA_3,4:SCHEMA_4,5:SCHEMA_5,6:SCHEMA_6}.get(version,SCHEMA)):
                raise HistoryError("Неизвестная структура истории.",503,"history_schema_unsupported")
            self.connection.execute("PRAGMA foreign_keys=ON")
            self.connection.execute("PRAGMA journal_mode=DELETE")
            self.connection.execute("PRAGMA synchronous=FULL")
            if version<SCHEMA_VERSION:
                migrations=(BASE_SCHEMA,TRACE_SCHEMA,AUDIO_SCHEMA,CONTEXT_SCHEMA,EXPERIMENT_SCHEMA,EXECUTION_SCHEMA,WINDOW_SCHEMA)
                upgrades=''.join(migrations[version:])
                self.connection.executescript(f"BEGIN IMMEDIATE;{upgrades}PRAGMA user_version={SCHEMA_VERSION};COMMIT;")
            self.details=TraceStore(self)
            self.audio=AudioArchive(self)
            with self.transaction() as db:
                db.execute("UPDATE operations SET status='interrupted',ended_at=?,reason_code='previous_instance_exit' WHERE status='running'",(stamp(),))
                for row in db.execute("SELECT id FROM sessions WHERE archive_status='active'").fetchall():
                    now=stamp();sid=row["id"]
                    db.execute("UPDATE sessions SET archive_status='interrupted',ended_at=?,close_reason='previous_instance_exit',partial=1 WHERE id=?",(now,sid))
                    db.execute("UPDATE generations SET archive_status='interrupted',ended_at=? WHERE session_id=? AND archive_status='active'",(now,sid))
                    self._event(db,sid,None,None,"session.interrupted",None,"previous_instance_exit")
        except Exception:
            self.close()
            raise

    @contextmanager
    def transaction(self):
        with self.lock:
            if self.connection is None:raise HistoryError("История закрыта.",503,"history_unavailable")
            db=self.connection
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    def _session(self,db,sid):
        row=db.execute("SELECT * FROM sessions WHERE id=?",(sid,)).fetchone()
        if row is None:raise HistoryError("Сеанс не найден.",404,"session_not_found")
        return row

    def _event(self,db,sid,generation,stage,event,state,reason=None):
        seq=db.execute("SELECT last_event_seq FROM sessions WHERE id=?",(sid,)).fetchone()[0]+1
        if reason is not None and not re.fullmatch(r"[a-z0-9_.-]{1,64}",str(reason)):reason="processing_error"
        db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?)",(sid,seq,generation,stamp(),stage,event,state,reason))
        db.execute("UPDATE sessions SET last_event_seq=? WHERE id=?",(seq,sid))
        return seq

    def begin(self,sid,payload,view,source_signature,config=None):
        recording=recording_options(payload.get("recording"))
        # Accepting a continuous session also commits its first generation.
        # Live audio allocation may follow, but a crash in between stays readable.
        if view.get("generation")==0:view=dict(view,generation=1)
        config=config or {}
        configuration=dict(profile=copy.deepcopy(payload["profile"]),recording=recording,
            engine_version=config.get("engine_version",VERSION),python_version=sys.version.split()[0],
            policy=config.get("policy","not_reported"),
            model_revisions=copy.deepcopy(config.get("model_revisions",{"status":"not_reported"})))
        for name in ("orchestration","contracts","react","participants","react_v5_options"):
            if name in config:configuration[name]=copy.deepcopy(config[name])
        if 'subtitles' in view:configuration['subtitles']=archive_view(dict(subtitles=view['subtitles']),recording['save_text'])['subtitles']
        encoded=packed(configuration)
        with self.transaction() as db:
            profile_id=sid+":profile"
            db.execute("INSERT INTO profile_snapshots VALUES(?,?,?,?)",
                (profile_id,hashlib.sha256(encoded.encode()).hexdigest(),configuration["engine_version"],encoded))
            db.execute("""INSERT INTO sessions(id,profile_id,instance_id,started_at,client,mode,source_name,state,archive_status,recording_json)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",(sid,profile_id,self.instance_id,stamp(),payload["client"],payload["mode"],
                    view.get("source_name","Видео"),view["state"],"active",packed(recording)))
            db.execute("INSERT INTO sources VALUES(?,?,?,?,?,?,?)",(sid+":source",sid,payload["source"]["kind"],
                view.get("source_name","Видео"),packed(list(source_signature)),"torrent_file" if payload["source"]["kind"]=="torrserver" else "file_metadata",payload["source"].get("audio_stream_index")))
            self._record(db,sid,view,"session.opened","opened")
            binding=payload.get('_experiment_binding')
            if binding is not None:
                db.execute('INSERT INTO experiment_executions VALUES(?,?,?,?)',(binding['experiment_id'],sid,stamp(),packed(binding['snapshot'])))
        return dict(profile_snapshot_id=profile_id,source_scope_id=sid+":source")

    def _record(self,db,sid,view,event,reason=None,preserve_snapshot=False):
        session=self._session(db,sid)
        if session["archive_status"]!="active":return
        recording=json.loads(session["recording_json"])
        safe=archive_view(view,recording["save_text"])
        rows=safe.pop("utterances")
        generation=view.get("generation",0)
        if type(generation) is not int or generation<0:raise HistoryError("Неверное поколение.")
        if generation<session["latest_generation"]:raise HistoryError("Поколение устарело.",409,"stale_history_generation")
        if preserve_snapshot:
            self._event(db,sid,generation or None,view.get("stage"),event,view["state"],reason)
            db.execute("UPDATE sessions SET state=? WHERE id=?",(view["state"],sid))
            return
        if generation:
            existing=db.execute("SELECT * FROM generations WHERE session_id=? AND generation=?",(sid,generation)).fetchone()
            track=view.get("audio_stream_index")
            if track is None:track=db.execute("SELECT requested_track FROM sources WHERE session_id=?",(sid,)).fetchone()[0]
            if existing is None:
                parent=session["latest_generation"] or None
                if parent:db.execute("UPDATE generations SET archive_status='retired',ended_at=? WHERE session_id=? AND generation=?",(stamp(),sid,parent))
                start=view.get("audio_start_s",view.get("range",{}).get("from_s",0))
                db.execute("INSERT INTO generations VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (sid,generation,sid+":source",track,start,parent,reason or "processing_restarted",stamp(),None,"active",packed(safe)))
            else:
                if existing["audio_stream_index"] is not None and track is not None and existing["audio_stream_index"]!=track:
                    raise HistoryError("Дорожка не совпала с поколением.",code="invalid_generation_scope")
                db.execute("UPDATE generations SET audio_stream_index=COALESCE(audio_stream_index,?),snapshot_json=? WHERE session_id=? AND generation=?",
                    (track,packed(safe),sid,generation))
            for row in rows:
                uid=row["utterance_id"];start=row["start_s"];end=row["end_s"]
                original=db.execute("SELECT * FROM utterances WHERE session_id=? AND utterance_id=?",(sid,uid)).fetchone()
                if original is None:
                    source={k:row.get(k) for k in ("original_text","start_s","end_s")}
                    db.execute("INSERT INTO utterances VALUES(?,?,?,?,?,?)",(sid,uid,generation,start,end,packed(source)))
                else:
                    previous=db.execute("SELECT audio_stream_index FROM generations WHERE session_id=? AND generation=?",(sid,original["origin_generation"])).fetchone()[0]
                    source=json.loads(original["source_json"])
                    if original["start_s"]!=start or original["end_s"]!=end or (previous is not None and track is not None and previous!=track):
                        raise HistoryError("Нельзя изменить происхождение реплики.",code="invalid_generation_scope")
                    if recording["save_text"] and source["original_text"]!=row.get("original_text"):
                        raise HistoryError("Исходная реплика изменилась.",code="invalid_generation_scope")
                db.execute("INSERT OR IGNORE INTO generation_utterances VALUES(?,?,?,NULL)",(sid,generation,uid))
                current=db.execute("""SELECT r.content_hash FROM generation_utterances m LEFT JOIN replica_revisions r ON r.id=m.current_revision_id
                    WHERE m.session_id=? AND m.generation=? AND m.utterance_id=?""",(sid,generation,uid)).fetchone()
                encoded=packed(row);digest=hashlib.sha256(encoded.encode()).hexdigest()
                if current["content_hash"]!=digest:
                    number=db.execute("SELECT COALESCE(MAX(revision_no),0)+1 FROM replica_revisions WHERE session_id=? AND utterance_id=?",(sid,uid)).fetchone()[0]
                    revision_id=uuid.uuid4().hex
                    db.execute("INSERT INTO replica_revisions VALUES(?,?,?,?,?,?,?,?)",
                        (revision_id,sid,generation,uid,number,stamp(),digest,encoded))
                    db.execute("UPDATE generation_utterances SET current_revision_id=? WHERE session_id=? AND generation=? AND utterance_id=?",(revision_id,sid,generation,uid))
        db.execute("UPDATE sessions SET state=?,latest_generation=? WHERE id=?",(view["state"],generation,sid))
        self._event(db,sid,generation or None,view.get("stage"),event,view["state"],reason)

    def record(self,sid,view,event,reason=None,preserve_snapshot=False):
        with self.transaction() as db:self._record(db,sid,view,event,reason,preserve_snapshot=preserve_snapshot)

    def save_measurements(self,sid,generation,summary):
        """Late cancellation accounting changes only metadata of its own generation."""
        from engine.shared.measurements import archive
        with self.transaction() as db:
            row=db.execute('SELECT snapshot_json FROM generations WHERE session_id=? AND generation=?',(sid,generation)).fetchone()
            if row is None:return
            value=json.loads(row['snapshot_json']);value['execution_stats']=archive(summary)
            db.execute('UPDATE generations SET snapshot_json=? WHERE session_id=? AND generation=?',(packed(value),sid,generation))

    def finish(self,sid,view,reason,partial=False):
        with self.transaction() as db:
            session=self._session(db,sid)
            if partial:db.execute("UPDATE sessions SET partial=1 WHERE id=?",(sid,))
            # Closing transport must not erase the last completed or failed result.
            if view.get("state")=="cancelled" and session["state"] in {"failed","ready"}:
                view=dict(view,state=session["state"])
            self._record(db,sid,view,"session.closed",reason)
            now=stamp()
            db.execute("UPDATE sessions SET archive_status='closed',ended_at=?,close_reason=? WHERE id=? AND archive_status='active'",(now,reason,sid))
            db.execute("UPDATE generations SET archive_status='closed',ended_at=? WHERE session_id=? AND archive_status='active'",(now,sid))

    def mark_partial(self,sid):
        with self.transaction() as db:db.execute("UPDATE sessions SET partial=1 WHERE id=?",(sid,))

    def _generation(self,db,session,generation):
        if generation is None:generation=session["latest_generation"]
        if type(generation) is not int or not 1<=generation<2**63:raise HistoryError("Неверное поколение.")
        row=db.execute("SELECT * FROM generations WHERE session_id=? AND generation=?",(session["id"],generation)).fetchone()
        if row is None:raise HistoryError("Поколение не найдено.",404,"generation_not_found")
        return row

    def _row(self,db,sid,generation,uid,revision_id=None):
        member=db.execute("""SELECT m.current_revision_id,u.origin_generation FROM generation_utterances m
            JOIN utterances u USING(session_id,utterance_id)
            WHERE m.session_id=? AND m.generation=? AND m.utterance_id=?""",(sid,generation,uid)).fetchone()
        if member is None:raise HistoryError("Реплика не найдена.",404,"utterance_not_found")
        revision=db.execute("SELECT * FROM replica_revisions WHERE id=? AND session_id=? AND generation=? AND utterance_id=?",
            (revision_id or member["current_revision_id"],sid,generation,uid)).fetchone()
        if revision is None:raise HistoryError("Версия не найдена.",404,"revision_not_found")
        row=json.loads(revision["data_json"])
        row.update(revision_id=revision["id"],revision_no=revision["revision_no"],generation=generation,origin_generation=member["origin_generation"])
        return row

    def snapshot(self,sid,generation=None):
        with self.lock:
            db=self.connection;session=self._session(db,sid)
            gen=self._generation(db,session,generation)
            profile=db.execute("SELECT * FROM profile_snapshots WHERE id=?",(session["profile_id"],)).fetchone()
            config=json.loads(profile["config_json"]);view=json.loads(gen["snapshot_json"])
            rows=db.execute("SELECT utterance_id FROM generation_utterances WHERE session_id=? AND generation=?",(sid,gen["generation"])).fetchall()
            view["utterances"]=sorted((self._row(db,sid,gen["generation"],r["utterance_id"]) for r in rows),key=lambda r:(r["start_s"],r["utterance_id"]))
            history="partial" if session["partial"] or session["archive_status"]=="interrupted" else "recording" if session["archive_status"]=="active" else "saved"
            view.update(session_id=sid,profile=copy.deepcopy(config["profile"]),generation=gen["generation"],
                historical=True,read_only=True,archive_status=session["archive_status"],
                started_at=session["started_at"],ended_at=session["ended_at"],close_reason=session["close_reason"],
                client=session["client"],mode=session["mode"],recording=config["recording"],
                source_scope_id=sid+":source",history=dict(status=history,reason=session["close_reason"]),
                profile_snapshot=dict(id=profile["id"],config_hash=profile["config_hash"],engine_version=profile["engine_version"],config=config),
                generations=[dict(generation=r["generation"],audio_stream_index=r["audio_stream_index"],start_s=r["start_s"],
                    reason=r["reason"],archive_status=r["archive_status"]) for r in db.execute(
                    "SELECT * FROM generations WHERE session_id=? ORDER BY generation",(sid,))])
            return view

    def utterance(self,sid,uid,generation=None,revision_id=None):
        with self.lock:
            db=self.connection;session=self._session(db,sid)
            gen=self._generation(db,session,generation)
            row=self._row(db,sid,gen["generation"],uid,revision_id)
            row["versions"]=[dict(revision_id=r["id"],revision_no=r["revision_no"],generation=r["generation"],created_at=r["created_at"])
                for r in db.execute("SELECT * FROM replica_revisions WHERE session_id=? AND utterance_id=? ORDER BY revision_no DESC",(sid,uid))]
            row["clips"]=[r for r in self.audio.items(sid,dict(generation=gen["generation"],utterance_id=uid,revision_id=row["revision_id"]))["items"] if r["availability"]=="available"]
            return row

    def diagnostics(self,sid,generation=None):
        from engine.audio_translation.history.diagnostics import summarize
        return summarize(self,sid,generation)

    def delete_sessions(self,session_ids):
        """Delete a bounded, explicit set. A stale list cannot remove a live session."""
        if (not isinstance(session_ids,list) or not 1<=len(session_ids)<=100 or
                any(not isinstance(s,str) or not re.fullmatch(r"[a-f0-9]{32}",s) for s in session_ids)):
            raise HistoryError("Неверный список сеансов для удаления.")
        with self.lock:
            with self.transaction() as db:
                marks=",".join("?" for _ in session_ids)
                # Strict lab runs are playback over a gated PCM feed. Their registry
                # is external and may be absent when this archive is opened alone.
                rows=db.execute(f"""SELECT id,profile_id FROM sessions WHERE id IN ({marks})
                    AND archive_status IN ('closed','interrupted') AND mode!='experiment'
                    AND NOT (client='lab' AND EXISTS (
                        SELECT 1 FROM sources src WHERE src.session_id=sessions.id AND src.kind='pcm_stream'))
                    AND NOT EXISTS (SELECT 1 FROM experiment_executions e WHERE e.session_id=sessions.id)""",
                    session_ids).fetchall()
                if not rows:return dict(deleted=[],cleanup_pending=0)
                ids=[row["id"] for row in rows]
                scope="session_id IN ("+",".join("?" for _ in ids)+")"
                objects=db.execute(f"SELECT id,object_ref FROM archive_artifacts WHERE {scope} AND object_ref IS NOT NULL",ids).fetchall()
                db.execute(f"DELETE FROM archive_artifact_replicas WHERE artifact_id IN (SELECT id FROM archive_artifacts WHERE {scope})",ids)
                # Break the current revision back-reference before dropping revision rows.
                db.execute(f"UPDATE generation_utterances SET current_revision_id=NULL WHERE {scope}",ids)
                for table in ("archive_artifacts","operation_events","operation_utterances","operation_context",
                              "operations","events","replica_revisions","generation_utterances","utterances","generations","sources"):
                    db.execute(f"DELETE FROM {table} WHERE {scope}",ids)
                db.executemany("DELETE FROM sessions WHERE id=?",[(sid,) for sid in ids])
                db.executemany("""DELETE FROM profile_snapshots WHERE id=? AND NOT EXISTS
                    (SELECT 1 FROM sessions WHERE profile_id=profile_snapshots.id)""",[(r["profile_id"],) for r in rows])
                retained={r[0] for r in db.execute("SELECT object_ref FROM archive_artifacts WHERE object_ref IS NOT NULL")} if objects else set()
            # A rollback must leave every archived clip playable.
            pending=self.audio.discard((aid,ref) for aid,ref in objects if ref not in retained)
            return dict(deleted=ids,cleanup_pending=pending)

    def sessions(self,filters=None):
        filters=dict(filters or {})
        if set(filters)-{"client","mode","state","archive_status","source_label","started_from","started_before","limit","cursor"}:
            raise HistoryError("Неизвестный фильтр.")
        limit=filters.pop("limit",20);cursor=filters.pop("cursor",None)
        if isinstance(limit,str) and limit.isascii() and limit.isdecimal():limit=int(limit)
        if type(limit) is not int or not 1<=limit<=100:raise HistoryError("Размер страницы должен быть от 1 до 100.")
        where=[];values=[]
        if "source_label" in filters:
            label=filters["source_label"]
            if not isinstance(label,str) or not label.strip() or len(label)>1024:
                raise HistoryError("Укажите название источника.")
            where.append("s.source_name=?")
            values.append(label)
        for key,allowed in (("client",{"lab","kadr"}),("mode",{"playback","experiment"}),
                ("state",{"processing","ready","active","failed","cancelled"}),
                ("archive_status",{"active","closed","interrupted"})):
            if key in filters:
                if filters[key] not in allowed:raise HistoryError("Недопустимое значение фильтра.")
                where.append(key+"=?");values.append(filters[key])
        for key,op in (("started_from",">="),("started_before","<")):
            if key in filters:
                try:
                    date=datetime.fromisoformat(filters[key].replace("Z","+00:00"))
                    if date.tzinfo is None:raise ValueError()
                    date=date.astimezone(timezone.utc).isoformat(timespec="microseconds")
                except (AttributeError,TypeError,ValueError):
                    raise HistoryError("Требуется время с часовым поясом.") from None
                filters[key]=date;where.append("started_at"+op+"?");values.append(date)
        digest=hashlib.sha256(packed(filters).encode()).hexdigest()
        if cursor is not None:
            try:
                if not isinstance(cursor,str) or not 1<=len(cursor)<=2048:raise ValueError()
                position=json.loads(base64.b64decode(cursor.encode(),altchars=b"-_",validate=True))
                if set(position)!={"filter","time","id"} or position["filter"]!=digest or not isinstance(position["time"],str) or not isinstance(position["id"],str):raise ValueError()
                with self.lock:
                    if not self.connection.execute("SELECT 1 FROM sessions WHERE started_at=? AND id=?",(position["time"],position["id"])).fetchone():raise ValueError()
                where.append("(s.started_at<? OR (s.started_at=? AND s.id<?))")
                values.extend((position["time"],position["time"],position["id"]))
            except (TypeError,ValueError,UnicodeError):
                raise HistoryError("Курсор не подходит этой выборке.",code="invalid_cursor") from None
        sql="SELECT s.*,p.engine_version,p.config_json FROM sessions s JOIN profile_snapshots p ON p.id=s.profile_id"+(" WHERE "+" AND ".join(where) if where else "")+" ORDER BY s.started_at DESC,s.id DESC LIMIT ?"
        with self.lock:rows=self.connection.execute(sql,values+[limit+1]).fetchall()
        items=[dict(session_id=r["id"],started_at=r["started_at"],ended_at=r["ended_at"],
            client=r["client"],mode=r["mode"],source_label=r["source_name"],state=r["state"],
            engine_version=r["engine_version"],profile=json.loads(r["config_json"])["profile"],
            archive_status=r["archive_status"],generation=r["latest_generation"],
            history_status="partial" if r["partial"] or r["archive_status"]=="interrupted" else "recording" if r["archive_status"]=="active" else "saved")
            for r in rows[:limit]]
        next_cursor=None
        if len(rows)>limit:
            row=rows[limit-1]
            next_cursor=base64.urlsafe_b64encode(packed(dict(filter=digest,time=row["started_at"],id=row["id"])).encode()).decode()
        return dict(items=items,next_cursor=next_cursor)

    def contains(self,sid):
        with self.lock:return self.connection.execute("SELECT 1 FROM sessions WHERE id=?",(sid,)).fetchone() is not None

    def close(self):
        with self.lock:
            if hasattr(self,"audio"):self.audio.close()
            if self.connection is not None:
                self.connection.close();self.connection=None
            if self.owner is not None:
                if self.locked:
                    self.owner.seek(0)
                    if os.name=="nt":
                        import msvcrt
                        msvcrt.locking(self.owner.fileno(),msvcrt.LK_UNLCK,1)
                    else:
                        import fcntl
                        fcntl.flock(self.owner.fileno(),fcntl.LOCK_UN)
                    self.locked=False
                self.owner.close();self.owner=None
