"""Persist actual operations. Payloads exist only under explicit recording permission."""
import base64
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib,json,math,time,uuid,re

SCHEMA='''
CREATE TABLE operations(
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
 generation INTEGER NOT NULL, input_generation INTEGER NOT NULL, kind TEXT NOT NULL, stage TEXT NOT NULL,
 started_at TEXT NOT NULL, ended_at TEXT, duration_ms REAL, status TEXT NOT NULL,
 error_type TEXT, reason_code TEXT, related_ids_json TEXT NOT NULL, details_json TEXT,
 UNIQUE(session_id,id), FOREIGN KEY(session_id,generation) REFERENCES generations(session_id,generation));
CREATE TABLE operation_utterances(
 operation_id TEXT NOT NULL, session_id TEXT NOT NULL, generation INTEGER NOT NULL,
 utterance_id TEXT NOT NULL, revision_id TEXT,
 PRIMARY KEY(operation_id,generation,utterance_id),
 FOREIGN KEY(session_id,operation_id) REFERENCES operations(session_id,id),
 FOREIGN KEY(session_id,generation,utterance_id) REFERENCES generation_utterances(session_id,generation,utterance_id),
 FOREIGN KEY(revision_id) REFERENCES replica_revisions(id));
CREATE TABLE operation_events(
 session_id TEXT NOT NULL,event_seq INTEGER NOT NULL,operation_id TEXT NOT NULL,
 PRIMARY KEY(session_id,event_seq),
 FOREIGN KEY(session_id,event_seq) REFERENCES events(session_id,event_seq),
 FOREIGN KEY(session_id,operation_id) REFERENCES operations(session_id,id));
CREATE INDEX operation_session ON operations(session_id,generation,started_at);
'''

CONTEXT_SCHEMA='''
CREATE TABLE operation_context(
 operation_id TEXT PRIMARY KEY,session_id TEXT NOT NULL,parent_id TEXT,node TEXT,attempt INTEGER CHECK(attempt>0),checks_json TEXT,
 FOREIGN KEY(session_id,operation_id) REFERENCES operations(session_id,id),
 FOREIGN KEY(session_id,parent_id) REFERENCES operations(session_id,id));
'''
WINDOW_SCHEMA='''
CREATE TABLE operation_windows(
 operation_id TEXT PRIMARY KEY REFERENCES operations(id) ON DELETE CASCADE,
 from_s REAL NOT NULL CHECK(from_s>=0), to_s REAL NOT NULL CHECK(to_s>from_s));
'''
CURRENT_OPERATION=ContextVar('kadr_operation',default=None)

def media_range(kind,parameters):
    """Only engine-owned window bounds may be retained without input recording."""
    if kind not in ('chunk.prepare','chunk.v5_recognition') or not isinstance(parameters,dict):
        return None
    start,end=parameters.get('from_s'),parameters.get('to_s')
    if all(type(value) in (int,float) for value in (start,end)) and 0<=start<end<float('inf'):
        return float(start),float(end)
    return None

def encode(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)

class TraceStore:
    def __init__(self,history):self.history=history
    def begin(self,sid,generation,kind,stage,ids=(),input=None,instructions=None,parameters=None,parent_id=None,node=None,attempt=None):
        from engine.audio_translation.history.store import stamp
        opid=uuid.uuid4().hex
        with self.history.transaction() as db:
            session=self.history._session(db,sid)
            if parent_id is not None:
                parent=db.execute('SELECT generation,status FROM operations WHERE id=? AND session_id=?',(parent_id,sid)).fetchone()
                if parent is None or parent['generation']!=generation or parent['status']!='running':
                    from engine.audio_translation.history.store import HistoryError
                    raise HistoryError('Недоступный родитель операции.')
            if node is not None and (not isinstance(node,str) or not re.fullmatch(r'[a-z0-9_.-]{1,64}',node)):raise ValueError('Invalid node.')
            if attempt is not None and (type(attempt) is not int or not 1<=attempt<=100):raise ValueError('Invalid attempt.')
            allowed=json.loads(session['recording_json'])['save_inputs']
            details=encode(dict(input=input,instructions=instructions,parameters=parameters)) if allowed else None
            db.execute('INSERT INTO operations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (opid,sid,generation,generation,kind,stage,stamp(),None,None,'running',None,None,encode(list(ids)),details))
            db.execute('INSERT INTO operation_context VALUES(?,?,?,?,?,?)',(opid,sid,parent_id,node,attempt,None))
            bounds=media_range(kind,parameters)
            if bounds:
                db.execute('INSERT INTO operation_windows VALUES(?,?,?)',(opid,*bounds))
            seq=self.history._event(db,sid,generation,stage,'operation.started','running')
            db.execute('INSERT INTO operation_events VALUES(?,?,?)',(sid,seq,opid))
        return opid
    def finish(self,opid,status,duration_ms,ids=(),result=None,raw=None,error_type=None,reason_code=None,checks=()):
        from engine.audio_translation.history.store import stamp
        with self.history.transaction() as db:
            op=db.execute('SELECT * FROM operations WHERE id=?',(opid,)).fetchone()
            if not op or op['status']!='running':return
            reason=reason_code if isinstance(reason_code,str) and re.fullmatch(r'[a-z0-9_.-]{1,64}',reason_code) else 'processing_error' if status=='failed' else None
            details=None
            if op['details_json'] is not None:
                content=json.loads(op['details_json']);content.update(result=result,raw_response=raw);details=encode(content)
            db.execute('UPDATE operations SET ended_at=?,duration_ms=?,status=?,error_type=?,reason_code=?,related_ids_json=?,details_json=? WHERE id=?',
                (stamp(),duration_ms,status,error_type,reason,encode(list(ids)),details,opid))
            summaries=[]
            for check in checks:
                if not isinstance(check,dict) or not isinstance(check.get('name'),str) or not re.fullmatch(r'[a-z0-9_.-]{1,64}',check['name']) or check.get('status') not in ('passed','failed','unknown'):continue
                item=dict(name=check['name'],status=check['status'])
                if op['details_json'] is not None and isinstance(check.get('evidence'),str):item['evidence']=check['evidence'][:600]
                summaries.append(item)
            db.execute('UPDATE operation_context SET checks_json=? WHERE operation_id=?',(encode(summaries),opid))
            seq=self.history._event(db,op['session_id'],op['generation'],op['stage'],'operation.'+status,status,reason)
            db.execute('INSERT INTO operation_events VALUES(?,?,?)',(op['session_id'],seq,opid))
    def bind(self,opids,sid,generation):
        with self.history.transaction() as db:
            group_ids=set()
            for opid in opids:
                row=db.execute('SELECT related_ids_json FROM operations WHERE id=? AND session_id=?',(opid,sid)).fetchone()
                if row:group_ids.update(json.loads(row[0]))
            for opid in opids:
                op=db.execute('SELECT * FROM operations WHERE id=? AND session_id=?',(opid,sid)).fetchone()
                if op is None:continue
                changed=op['generation']!=generation
                db.execute('UPDATE operations SET generation=? WHERE id=?',(generation,opid))
                ids=json.loads(op['related_ids_json'])
                if not ids and op['kind'].startswith('llm.'):
                    parent=db.execute('SELECT p.related_ids_json FROM operation_context c '
                        'JOIN operations p ON p.id=c.parent_id AND p.session_id=c.session_id '
                        'WHERE c.operation_id=? AND c.session_id=? AND p.input_generation=?',
                        (opid,sid,op['input_generation'])).fetchone()
                    if parent:ids=json.loads(parent[0])
                if not ids and op['kind'] in ('model.asr','model.separation','model.source_analysis'):ids=sorted(group_ids)
                for uid in ids:
                    row=db.execute('SELECT current_revision_id FROM generation_utterances WHERE session_id=? AND generation=? AND utterance_id=?',(sid,generation,uid)).fetchone()
                    if row:
                        inserted=db.execute('INSERT OR IGNORE INTO operation_utterances VALUES(?,?,?,?,?)',(opid,sid,generation,uid,row[0]))
                        changed=changed or inserted.rowcount>0
                if changed:
                    seq=self.history._event(db,sid,generation,op['stage'],'operation.bound',op['status'])
                    db.execute('INSERT INTO operation_events VALUES(?,?,?)',(sid,seq,opid))
    def records(self,sid,filters=None):
        from engine.audio_translation.history.store import HistoryError
        filters=dict(filters or {})
        if set(filters)-{'generation','utterance_id','revision_id','from_s','to_s','limit','cursor'}:raise HistoryError('Неизвестный фильтр трассы.')
        limit=filters.pop('limit',50);cursor=filters.pop('cursor',None)
        try:limit=int(limit)
        except (ValueError,TypeError):raise HistoryError('Неверный размер страницы.') from None
        if not 1<=limit<=200:raise HistoryError('Неверный размер страницы.')
        if 'revision_id' in filters and not filters.get('utterance_id'):raise HistoryError('Для версии укажите реплику.')
        bounds='from_s' in filters or 'to_s' in filters
        if bounds and (filters.get('utterance_id') or not {'from_s','to_s'}<=set(filters)):raise HistoryError('Выберите реплику либо обе границы.')
        if bounds:
            try:
                a,b=float(filters['from_s']),float(filters['to_s'])
                if not math.isfinite(a+b) or not 0<=a<b:raise ValueError()
            except (ValueError,TypeError):raise HistoryError('Неверный интервал.') from None
            filters.update(from_s=a,to_s=b)
        digest=hashlib.sha256(encode(dict(sid=sid,filters=filters)).encode()).hexdigest();after=0
        if cursor:
            try:
                value=json.loads(base64.b64decode(cursor.encode(),altchars=b'-_',validate=True))
                if value['filter']!=digest or type(value['seq']) is not int or not 0<value['seq']<2**63:raise ValueError()
                after=value['seq']
            except (KeyError,ValueError,TypeError,UnicodeError):raise HistoryError('Неверный курсор трассы.',code='invalid_cursor') from None
        with self.history.lock:
            db=self.history.connection;session=self.history._session(db,sid)
            gen=filters.get('generation')
            if gen is not None:self.history._generation(db,session,gen)
            if filters.get('utterance_id'):
                uid=filters['utterance_id']
                if filters.get('revision_id'):
                    found=db.execute('SELECT 1 FROM replica_revisions WHERE id=? AND session_id=? AND utterance_id=?'+(' AND generation=?' if gen else ''),
                        [filters['revision_id'],sid,uid]+([gen] if gen else [])).fetchone()
                else:found=db.execute('SELECT 1 FROM utterances WHERE session_id=? AND utterance_id=?',(sid,uid)).fetchone()
                if not found:raise HistoryError('Реплика или версия не найдена.',404,'revision_not_found' if filters.get('revision_id') else 'utterance_not_found')
            where=['e.session_id=?','e.event_seq>?'];values=[sid,after]
            if gen is not None:where.append('COALESCE(o.generation,e.generation)=?');values.append(gen)
            membership=[];mv=[]
            if filters.get('utterance_id'):membership.append('m.utterance_id=?');mv.append(filters['utterance_id'])
            if filters.get('revision_id'):membership.append('m.revision_id=?');mv.append(filters['revision_id'])
            if bounds:membership.extend(['u.start_s<?','u.end_s>?']);mv.extend([filters['to_s'],filters['from_s']])
            if membership:
                match='EXISTS(SELECT 1 FROM operation_utterances m JOIN utterances u USING(session_id,utterance_id) WHERE m.operation_id=o.id AND '+' AND '.join(membership)+')'
                if bounds:
                    match='((w.from_s<? AND w.to_s>?) OR '+match+')'
                    values.extend([filters['to_s'],filters['from_s']])
                where.append(match)
                values.extend(mv)
            sql=('SELECT e.*,oe.operation_id,w.from_s,w.to_s,COALESCE(o.generation,e.generation) AS actual_generation '
                 'FROM events e LEFT JOIN operation_events oe USING(session_id,event_seq) '
                 'LEFT JOIN operations o ON o.id=oe.operation_id LEFT JOIN operation_windows w ON w.operation_id=o.id '
                 'WHERE '+' AND '.join(where)+' ORDER BY e.event_seq LIMIT ?')
            rows=db.execute(sql,values+[limit+1]).fetchall();items=[]
            for row in rows[:limit]:
                item=dict(event_seq=row['event_seq'],generation=row['actual_generation'],recorded_at=row['recorded_at'],stage=row['stage'],event=row['event_kind'],state=row['state'],reason=row['reason'])
                if row['operation_id']:
                    op=dict(db.execute('SELECT * FROM operations WHERE id=?',(row['operation_id'],)).fetchone())
                    if row['from_s'] is not None:
                        op['media_range']=dict(from_s=row['from_s'],to_s=row['to_s'])
                    details=op.pop('details_json');op.pop('related_ids_json')
                    context=db.execute('SELECT parent_id,node,attempt,checks_json FROM operation_context WHERE operation_id=?',(op['id'],)).fetchone()
                    op.update(parent_id=context['parent_id'] if context else None,node=context['node'] if context else None,
                              attempt=context['attempt'] if context else None,checks=json.loads(context['checks_json']) if context and context['checks_json'] else [])
                    links=db.execute('SELECT utterance_id,revision_id,generation FROM operation_utterances WHERE operation_id=? ORDER BY utterance_id',(op['id'],)).fetchall()
                    op.update(utterance_ids=[r['utterance_id'] for r in links],replicas=[dict(r) for r in links],details_availability='recorded' if details is not None else 'not_recorded',details=json.loads(details) if details else None)
                    item['operation']=op
                items.append(item)
            next_cursor=base64.urlsafe_b64encode(encode(dict(filter=digest,seq=rows[limit-1]['event_seq'])).encode()).decode() if len(rows)>limit else None
            resume=base64.urlsafe_b64encode(encode(dict(filter=digest,seq=rows[min(limit,len(rows))-1]["event_seq"])).encode()).decode() if rows else cursor
            return dict(items=items,next_cursor=next_cursor,resume_cursor=resume)

from engine.shared.instrumentation import Capture

class TraceRecorder:
    def __init__(self,store,job,generation=None,prefix=''):
        self.store,self.job=store,job;self.generation=generation or job['view']['generation'];self.prefix=prefix;self.opids=[];self.attempts={}
    def safe(self,method,*args,**kwargs):
        try:return getattr(self.store.history.details,method)(*args,**kwargs)
        except Exception:self.store._history_failure(self.job)
    @contextmanager
    def operation(self,kind,stage,ids=(),input=None,instructions=None,parameters=None,node=None,attempt=None):
        capture=Capture(ids);start=time.perf_counter()
        sid=self.job['view']['session_id']
        current=CURRENT_OPERATION.get()
        parent_id=current[1] if current and current[0]==sid else None
        if node is not None and attempt is None:
            counter=(parent_id,node);attempt=self.attempts.get(counter,0)+1;self.attempts[counter]=attempt
        elif current and current[0]==sid:
            node=node or current[2];attempt=attempt or current[3]
        opid=self.safe('begin',sid,self.generation,kind,stage,[self.prefix+i for i in ids],input,instructions,parameters,parent_id,node,attempt)
        token=CURRENT_OPERATION.set((sid,opid,node,attempt))
        if opid:self.opids.append(opid)
        try:
            yield capture
        except BaseException as error:
            if opid:self.safe('finish',opid,'cancelled' if isinstance(error,InterruptedError) else 'failed',(time.perf_counter()-start)*1000,[self.prefix+i for i in capture.ids],result=capture.result,raw=capture.raw,error_type=type(error).__name__,reason_code=getattr(error,'code','execution_cancelled' if isinstance(error,InterruptedError) else None),checks=capture.checks)
            raise
        else:
            if opid:self.safe('finish',opid,'succeeded',(time.perf_counter()-start)*1000,[self.prefix+i for i in capture.ids],capture.result,capture.raw,checks=capture.checks)
        finally:CURRENT_OPERATION.reset(token)
    def bind(self,generation=None):self.safe('bind',self.opids,self.job['view']['session_id'],generation or self.generation)
