"""Lab-owned experiment conditions, bindings and access log. No GPU imports."""
import hashlib
import json
import math
import sqlite3
import threading
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from lab.features.experiments import source as service
from lab.features.experiments.feed import Feed, RATE


def stamp():
    return datetime.now(timezone.utc).isoformat()


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',',':'), allow_nan=False)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def number(value):
    return type(value) in (int,float) and math.isfinite(value) and value >= 0


def same_configuration(saved,current):
    # An earlier V5 snapshot also serialized disabled features. Keep its stored bytes intact.
    if saved==current:return True
    if not isinstance(saved,dict) or saved.get('policy')!='react_v5':return False
    normalized=saved.copy()
    if normalized.get('sgr')==dict(enabled=False,schema_sha256=None,max_translation_retries=0):
        normalized.pop('sgr')
    for section,key in [('react','sgr'),('features','sgr_review')]:
        fields=saved.get(section)
        if isinstance(fields,dict) and fields.get(key) is False:
            normalized[section]={k:v for k,v in fields.items() if k!=key}
    return normalized==current


def validate(data):
    if not isinstance(data,dict) or set(data)-{'source','range','profile','experiment','recording','react_v5','subtitles'}:
        raise ValueError('Неизвестные условия опыта.')
    source, scene, options = (data.get(k) for k in ('source','range','experiment'))
    if not all(isinstance(v,dict) for v in (source,scene,options)):
        raise ValueError('Нужны источник, интервал и условия опыта.')
    if (set(source)-{'kind','path','audio_stream_index','expected_signature'} or source.get('kind')!='file'
            or not isinstance(source.get('path'),str) or not Path(source['path']).is_absolute()):
        raise ValueError('Нужен локальный файл.')
    index=source.get('audio_stream_index')
    if index is not None and (type(index) is not int or index<0):
        raise ValueError('Неверный номер дорожки.')
    if (set(scene)!={'from_s','to_s'} or not all(map(number,scene.values()))
            or not scene['from_s']<scene['to_s']<=86400):
        raise ValueError('Неверный интервал опыта.')
    subtitles=data.get('subtitles') or {}
    if (not isinstance(subtitles,dict) or set(options)-{'lookahead_s','initial_state','subtitle_mode','subtitle_access'}
            or not number(options.get('lookahead_s')) or options.get('initial_state','clean')!='clean'
            or options.get('subtitle_mode','none')!=subtitles.get('mode','none')
            or options.get('subtitle_access','none')!=subtitles.get('access','none')):
        raise ValueError('Неверные параметры доступа.')


def insufficient(view, limit, opened, following, waiting):
    clock=view.get('playback',{})
    state=view.get('scheduling',{})
    requested=state.get('requested_after_s')
    return (waiting and following and view.get('state') in ('active','processing')
            and not clock.get('paused',True) and requested is not None
            and abs(requested-opened)<.5/RATE and abs(limit-opened)<1/RATE
            and state.get('analyzed_until_s',math.inf)<=view['ready_until_s']+.5/RATE
            and view['ready_until_s']-clock['position_s']<clock['rate'])


class Registry:
    def __init__(self, client):
        self.client=client
        self.folder=client.directory.parent/'lab-experiments'
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock=threading.RLock()
        self.feed=None
        self.sid=None
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, created TEXT, key TEXT UNIQUE, fingerprint TEXT,
                conditions TEXT, sid TEXT UNIQUE, execution TEXT, access TEXT)""")

            # No decoder survives the laboratory process.
            for row in db.execute("SELECT sid,execution FROM runs WHERE json_extract(execution,'$.archive_status')='active'").fetchall():
                self.update_execution(db,row['sid'],row['execution'],'interrupted','interrupted')

    @staticmethod
    def update_execution(db,sid,raw,state,archive):
        execution=json.loads(raw)
        execution.update(state=state,archive_status=archive)
        if packed(execution)!=raw:
            db.execute('UPDATE runs SET execution=? WHERE sid=?',(packed(execution),sid))

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.folder/'runs.sqlite3')) as db:
            db.row_factory=sqlite3.Row
            with db:
                yield db

    def resolve(self, data, source):
        payload={k:data[k] for k in ('profile','react_v5','recording','subtitles') if k in data}
        with self.client.lock:
            self.client.ensure()
            return self.client.request('POST','/api/v1/profiles/resolve',dict(payload,video_signature=source['signature']))

    def create(self, data, key):
        if not isinstance(key,str) or not 1<=len(key)<=128:
            raise ValueError('Неверный ключ сохранения опыта.')
        validate(data)
        fingerprint=digest(packed(data))
        with self.db() as db:
            prior=db.execute('SELECT * FROM runs WHERE key=?',(key,)).fetchone()
        if prior is None:
            source=service.source_snapshot(data['source'])
            resolved=self.resolve(data,source)
            conditions=dict(data,contract_version='scene-experiment/2',source=source,**resolved)
            with self.db() as db:
                db.execute('INSERT OR IGNORE INTO runs(id,created,key,fingerprint,conditions) VALUES(?,?,?,?,?)',
                           (uuid.uuid4().hex,stamp(),key,fingerprint,packed(conditions)))
                prior=db.execute('SELECT * FROM runs WHERE key=?',(key,)).fetchone()
        if prior['fingerprint']!=fingerprint:
            raise ValueError('Ключ уже использован для других условий.')
        return self.view(prior)

    @staticmethod
    def view(row):
        if row is None:
            raise ValueError('Опыт не найден.')
        text=row['conditions']
        return dict(experiment_id=row['id'],created_at=row['created'],conditions=json.loads(text),
                    conditions_json=text,conditions_sha256=digest(text),status='started' if row['sid'] else 'prepared',
                    execution=json.loads(row['execution']) if row['execution'] else None)

    def session_ids(self):
        with self.db() as db:
            return {row[0] for row in db.execute("SELECT sid FROM runs WHERE sid IS NOT NULL")}

    def get(self, identifier):
        with self.db() as db:
            return self.view(db.execute('SELECT * FROM runs WHERE id=?',(identifier,)).fetchone())

    def list(self, before):
        with self.db() as db:
            seq=2**63-1
            if before is not None:
                cursor=db.execute('SELECT rowid FROM runs WHERE id=?',(before,)).fetchone()
                if not cursor:
                    raise ValueError('Неизвестный курсор опыта.')
                seq=cursor[0]
            rows=db.execute('SELECT * FROM runs WHERE rowid<? ORDER BY rowid DESC LIMIT 51',(seq,)).fetchall()
        items=[]
        for row in rows[:50]:
            item=self.view(row)
            c=item.pop('conditions')
            item.pop('conditions_json')
            items.append(dict(item,source_name=c['source']['name'],profile=c['profile'],range=c['range'],
                              lookahead_s=c['experiment']['lookahead_s']))
        return dict(items=items,next_cursor=rows[49]['id'] if len(rows)>50 else None)

    def start(self, identifier, expected):
        prior=self.get(identifier)
        if prior['execution']:
            return prior
        c=prior['conditions']
        source=c['source']
        current=service.source_snapshot(dict(source,expected_signature=source['signature']))
        if current['sha256']!=source['sha256'] or not same_configuration(c['configuration'],self.resolve(c,source)['configuration']):
            raise ValueError('Источник или профиль изменился. Подготовьте новый опыт.')
        start=c['range']['from_s']
        h=c['experiment']['lookahead_s']
        payload={k:c[k] for k in ('profile','recording','subtitles','react_v5') if k in c}
        with self.client.lock, self.lock:
            if expected!=(self.client.current or '-'):
                raise ValueError('Сеанс просмотра изменился.')
            feed=Feed(self.client,self.folder,c)
            sid=None
            try:
                payload.update(client='lab',mode='playback',source=feed.descriptor(),
                               playback=dict(position_s=start,paused=True,rate=1.))
                result=self.client.request('POST','/api/v1/sessions',payload,expected_session=expected,timeout=120)
                sid=result['session_id']
                execution=dict(session_id=sid,started_at=stamp(),archive_status='active',state=result['state'],
                               snapshot=dict(configuration=c['configuration'],audio_stream_index=feed.track))
                access=dict(experiment_id=identifier,position_s=start,lookahead_s=h,initial_lookahead_s=h,
                            changes=[],max_opened_until_s=start,ready_until_s=start,audio_access_until_s=start)
                with self.db() as db:
                    if db.execute('UPDATE runs SET sid=?,execution=?,access=? WHERE id=? AND sid IS NULL',
                                  (sid,packed(execution),packed(access),identifier)).rowcount!=1:
                        raise ValueError('Опыт уже запущен.')
            except BaseException:
                feed.close()
                if sid:
                    self.client.request('POST','/api/v1/sessions/'+sid+'/close',{})
                raise
            self.close()
            self.feed,self.sid=feed,sid
            feed.advance(start,h)
        return self.get(identifier)

    def annotate(self, view, seconds=None, waiting=False):
        sid=view.get('session_id')
        if not sid:
            return view
        with self.lock,self.db() as db:
            row=db.execute('SELECT access,execution FROM runs WHERE sid=?',(sid,)).fetchone()
            if not row:
                return view
            data=json.loads(row[0])
            if sid==self.sid:
                if view.get('state'):
                    self.update_execution(db,sid,row[1],view['state'],view.get('archive_status','active'))
                position=max(data['position_s'],view.get('playback',{}).get('position_s',data['position_s']))
                if seconds is not None:
                    if not number(seconds) or view.get('stage')=='complete':
                        raise ValueError('Изменение опережения недоступно.')
                    data['changes'].append(dict(previous=data['lookahead_s'],lookahead_s=seconds,
                                                position_s=position,applied_at=stamp()))
                    data['lookahead_s']=seconds
                self.feed.advance(position,data['lookahead_s'])
                opened=self.feed.cursor/RATE
                limit=min(self.feed.last/RATE,position+data['lookahead_s'])
                if not data['changes'] and insufficient(view,limit,opened,self.feed.proven_until>self.feed.cursor,waiting):
                    data['outcome']='insufficient_lookahead'
                data.update(position_s=position,ready_until_s=max(position,view.get('ready_until_s',position)),
                            audio_access_until_s=min(opened,limit),
                            max_opened_until_s=opened)
                if packed(data)!=row[0]:
                    db.execute('UPDATE runs SET access=? WHERE sid=?',(packed(data),sid))
            if data.get('outcome')=='insufficient_lookahead':
                return dict(view,experiment=data,message='Недостаточное опережение',waiting_reason='insufficient_lookahead')
            return dict(view,experiment=data)

    def close(self):
        with self.lock:
            if self.feed:
                self.feed.close()
                with self.db() as db:
                    raw=db.execute('SELECT execution FROM runs WHERE sid=?',(self.sid,)).fetchone()[0]
                    self.update_execution(db,self.sid,raw,'cancelled','closed')
            self.feed=self.sid=None
