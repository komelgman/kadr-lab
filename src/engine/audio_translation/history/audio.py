"""Immutable owned WAV objects, published before transactional references."""
import hashlib,hmac,json,os,re,secrets,shutil,threading,uuid,wave
from pathlib import Path

STAGES=('original','speech','background','tts_before_fit','tts_after_fit','mix')
SCHEMA='''
CREATE TABLE archive_artifacts(
 id TEXT PRIMARY KEY,session_id TEXT NOT NULL REFERENCES sessions(id),generation INTEGER NOT NULL,
 utterance_id TEXT,revision_id TEXT,stage TEXT NOT NULL,object_ref TEXT,
 size_bytes INTEGER,sha256 TEXT,offset_s REAL NOT NULL,duration_s REAL NOT NULL,
 sample_rate INTEGER,channels INTEGER,availability TEXT NOT NULL,reason TEXT,created_at TEXT NOT NULL,
 FOREIGN KEY(session_id,generation) REFERENCES generations(session_id,generation),
 FOREIGN KEY(session_id,generation,utterance_id) REFERENCES generation_utterances(session_id,generation,utterance_id),
 FOREIGN KEY(revision_id) REFERENCES replica_revisions(id));
CREATE TABLE archive_artifact_replicas(
 artifact_id TEXT NOT NULL REFERENCES archive_artifacts(id),revision_id TEXT NOT NULL REFERENCES replica_revisions(id),
 PRIMARY KEY(artifact_id,revision_id));
CREATE INDEX archive_scope ON archive_artifacts(session_id,generation,stage);
'''

class AudioArchive:
    def __init__(self,history):
        self.history=history;self.directory=history.directory/'objects';self.secret=secrets.token_bytes(32)
        self.cancelled=threading.Event()
        self.directory.mkdir(exist_ok=True)
        # Only files in this owned UUID namespace can be unfinished publications.
        referenced={r[0] for r in history.connection.execute('SELECT object_ref FROM archive_artifacts WHERE object_ref IS NOT NULL')}
        if self.directory.resolve()!=self.directory:return
        for path in self.directory.iterdir():
            if re.fullmatch(r'[a-f0-9]{32}\.(?:part|wav)',path.name) and path.resolve().parent==self.directory.resolve():
                if path.suffix=='.part' or 'objects/'+path.name not in referenced:
                    try:path.unlink(missing_ok=True)
                    except OSError:pass  # A reader may still have the file open on Windows.

    def discard(self,objects):
        pending=0
        for aid,ref in objects:
            try:
                if (not isinstance(aid,str) or not re.fullmatch(r'[a-f0-9]{32}',aid)
                        or ref!='objects/'+aid+'.wav' or self.directory.resolve()!=self.directory):
                    pending+=1
                    continue
                (self.directory/(aid+'.wav')).unlink(missing_ok=True)
            except (OSError,RuntimeError):
                pending+=1
        return pending

    def key(self,sid):return hmac.new(self.secret,sid.encode(),hashlib.sha256).hexdigest()
    def _path(self,reference):
        from engine.audio_translation.history.store import HistoryError
        if not isinstance(reference,str) or not re.fullmatch(r'objects/[a-f0-9]{32}\.wav',reference):raise HistoryError('Некорректный объект архива.',404,'artifact_not_found')
        path=(self.history.directory/reference).resolve()
        if path.parent!=self.directory.resolve():raise HistoryError('Объект вне архива.',404,'artifact_not_found')
        return path
    def publish(self,sid,generation,item,allowed=None):
        from engine.audio_translation.history.store import HistoryError, stamp
        stage=item['stage']
        if stage not in STAGES:raise HistoryError('Неверный этап записи.')
        with self.history.lock:
            session=self.history._session(self.history.connection,sid)
            self.history._generation(self.history.connection,session,generation)
            selected=json.loads(session['recording_json'])['save_stage_audio']
        if allowed is None:allowed=stage in selected
        aid=uuid.uuid4().hex;ref=None;size=digest=rate=channels=None;reason='not_recorded';availability='not_recorded'
        tmp=self.directory/(aid+'.part');final=self.directory/(aid+'.wav')
        if allowed:
            try:
                source=Path(item['path'])
                with source.open('rb') as src,tmp.open('xb') as dest:
                    shutil.copyfileobj(src,dest,1024*1024);dest.flush();os.fsync(dest.fileno())
                with wave.open(str(tmp),'rb') as audio:
                    rate=audio.getframerate();channels=audio.getnchannels();duration=audio.getnframes()/rate
                    if audio.getcomptype()!='NONE' or abs(duration-float(item['duration_s']))>.04:raise ValueError('invalid_wave')
                    expected=audio.getnframes()*channels*audio.getsampwidth();actual=0
                    while True:
                        block=audio.readframes(65536)
                        if not block:break
                        actual+=len(block)
                    if actual!=expected:raise ValueError('truncated_wave')
                size=tmp.stat().st_size
                with tmp.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
                os.replace(tmp,final);ref='objects/'+final.name;availability='available';reason=None
            except (OSError,ValueError,wave.Error):
                tmp.unlink(missing_ok=True);availability='unavailable';reason='publish_failed'
        uid=item.get('utterance_id');revision=None
        with self.history.transaction() as db:
            if uid:
                row=db.execute('SELECT current_revision_id FROM generation_utterances WHERE session_id=? AND generation=? AND utterance_id=?',(sid,generation,uid)).fetchone()
                if row is None:raise HistoryError('Неизвестная реплика записи.',code='invalid_generation_scope')
                revision=row[0]
            db.execute('INSERT INTO archive_artifacts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (aid,sid,generation,uid,revision,stage,ref,size,digest,item.get('offset_s',0),item['duration_s'],rate,channels,availability,reason,stamp()))
            if stage=='mix' and uid is None:
                db.execute('''INSERT INTO archive_artifact_replicas SELECT ?,m.current_revision_id
                    FROM generation_utterances m JOIN utterances u USING(session_id,utterance_id)
                    WHERE m.session_id=? AND m.generation=? AND m.current_revision_id IS NOT NULL AND u.start_s<? AND u.end_s>?''',
                    (aid,sid,generation,item.get('offset_s',0)+item['duration_s'],item.get('offset_s',0)))
            if availability=='unavailable':db.execute('UPDATE sessions SET partial=1 WHERE id=?',(sid,))
        return dict(artifact_id=aid,availability=availability,reason=reason)
    def _availability(self,row):
        if row['availability']!='available':return row['availability'],row['reason']
        try:
            path=self._path(row['object_ref']);stat=path.stat()
            with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
            if stat.st_size!=row['size_bytes'] or digest!=row['sha256']:return 'unavailable','integrity_mismatch'
            return 'available',None
        except (OSError,ValueError):return 'unavailable','file_missing'
    def _tts_matches(self,db,artifact,target):
        """A later mix can retain synthesis; a cleared synthesis is a hard boundary."""
        if not target or not artifact['revision_id']:return False
        origin=db.execute('SELECT * FROM replica_revisions WHERE id=?',(artifact['revision_id'],)).fetchone()
        if not origin or origin['revision_no']>target['revision_no']:return False
        data=json.loads(origin['data_json']);synthesis=data.get('synthesis')
        if not synthesis:return False
        for revision in db.execute('''SELECT data_json FROM replica_revisions WHERE session_id=? AND generation=?
            AND utterance_id=? AND revision_no BETWEEN ? AND ?''',
            (origin['session_id'],origin['generation'],origin['utterance_id'],origin['revision_no'],target['revision_no'])):
            value=json.loads(revision[0])
            if value.get('synthesis')!=synthesis:return False
            if artifact['stage']=='tts_after_fit' and value.get('fit')!=data.get('fit'):return False
        return True
    def items(self,sid,filters=None):
        from engine.audio_translation.history.store import HistoryError
        filters=dict(filters or {})
        if set(filters)-{'generation','utterance_id','revision_id'}:raise HistoryError('Неизвестный фильтр аудио.')
        with self.history.lock:
            db=self.history.connection;session=self.history._session(db,sid)
            gen=self.history._generation(db,session,filters.get('generation'));number=gen['generation']
            selected=json.loads(session['recording_json'])['save_stage_audio']
            revision=filters.get('revision_id')
            if revision:
                if not filters.get('utterance_id'):raise HistoryError('Для версии укажите реплику.')
                self.history._row(db,sid,number,filters['utterance_id'],revision)
            generations=[number];parent=gen['parent_generation']
            # Only source-derived stages may be inherited; synthesized outputs stay versioned.
            while parent:
                previous=self.history._generation(db,session,parent)
                if previous['audio_stream_index']!=gen['audio_stream_index']:break
                generations.append(parent);parent=previous['parent_generation']
            members={r['utterance_id']:r for r in db.execute('''SELECT r.* FROM generation_utterances m
                JOIN replica_revisions r ON r.id=m.current_revision_id WHERE m.session_id=? AND m.generation=?''',(sid,number))}
            if revision:members[filters['utterance_id']]=db.execute('SELECT * FROM replica_revisions WHERE id=?',(revision,)).fetchone()
            rows=db.execute('''SELECT a.* FROM archive_artifacts a LEFT JOIN replica_revisions r ON r.id=a.revision_id
                WHERE a.session_id=? ORDER BY a.generation DESC,COALESCE(r.revision_no,0) DESC,a.created_at DESC''',(sid,)).fetchall()
            items=[];seen=set()
            for row in rows:
                if row['generation']!=number and (row['stage'] not in STAGES[:3] or row['generation'] not in generations):continue
                uid=row['utterance_id']
                if row['stage'] in ('tts_before_fit','tts_after_fit'):
                    if not self._tts_matches(db,row,members.get(uid)):continue
                if row['stage']=='mix':
                    links=db.execute('''SELECT r.id,r.utterance_id FROM archive_artifact_replicas m
                        JOIN replica_revisions r ON r.id=m.revision_id WHERE m.artifact_id=?''',(row['id'],)).fetchall()
                    wanted=filters.get('utterance_id')
                    if wanted:
                        if not any(r['utterance_id']==wanted and members.get(wanted) and r['id']==members[wanted]['id'] for r in links):continue
                    elif any(not members.get(r['utterance_id']) or members[r['utterance_id']]['id']!=r['id'] for r in links):continue
                if filters.get('utterance_id') and uid not in (None,filters['utterance_id']):continue
                if uid and not db.execute('SELECT 1 FROM generation_utterances WHERE session_id=? AND generation=? AND utterance_id=?',(sid,number,uid)).fetchone():continue
                identity=(row['stage'],uid,row['offset_s'])
                if identity in seen:continue
                seen.add(identity);availability,reason=self._availability(row)
                value={k:row[k] for k in ('generation','utterance_id','revision_id','stage','size_bytes','sha256','offset_s','duration_s','sample_rate','channels')}
                value.update(artifact_id=row['id'],availability=availability,reason=reason,url=None)
                if availability=='available':value['url']=f"/api/v1/sessions/{sid}/archive/{row['id']}?key={self.key(sid)}"
                items.append(value)
            for stage in STAGES:
                if not any(r['stage']==stage for r in items):items.append(dict(artifact_id=None,stage=stage,generation=number,utterance_id=None,offset_s=None,duration_s=None,availability='not_recorded' if stage not in selected else 'unavailable',reason='not_recorded' if stage not in selected else 'not_produced',url=None))
            return dict(items=items)
    def media(self,sid,aid,key):
        from engine.audio_translation.history.store import HistoryError
        if not isinstance(key,str) or not secrets.compare_digest(key,self.key(sid)):raise HistoryError('Доступ запрещён.',403,'forbidden')
        with self.history.lock:
            self.history._session(self.history.connection,sid)
            row=self.history.connection.execute('SELECT * FROM archive_artifacts WHERE id=? AND session_id=?',(aid,sid)).fetchone()
            if row is None:raise HistoryError('Запись не найдена.',404,'artifact_not_found')
            available,reason=self._availability(row)
            if available!='available':raise HistoryError('Запись недоступна: '+str(reason),404,'artifact_unavailable')
            return self._path(row['object_ref']),self.cancelled
    def close(self):self.cancelled.set()
