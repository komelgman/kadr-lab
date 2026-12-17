"""Own the browser source while binding a strict engine experiment."""
import threading
from lab.adapters.engine import default_profile

class Experiments:
    def __init__(self,playback,engine):
        self.playback,self.engine=playback,engine
        self.start_lock=threading.Lock()

    def state(self,identifier):
        value=self.engine.experiment_get(identifier)
        session=self.engine.history_session(value['execution']['session_id']) if value['execution'] else None
        if session:value=self.engine.experiment_get(identifier)
        return dict(experiment=value,session=session)

    def start(self,identifier,owner):
        with self.start_lock:return self._start(identifier,owner)

    def _start(self,identifier,owner):
        if not isinstance(owner,str) or not owner:raise ValueError('Нужен владелец вкладки.')
        value=self.engine.experiment_get(identifier)
        if value['execution']:
            with self.playback.lock:
                job=self.playback.job
                if not job or job['view'].get('owner')!=owner or self.engine.current!=value['execution']['session_id']:
                    raise ValueError('Опыт уже запускался. Для нового чистого запуска сохраните новые условия.')
                return dict(playback=self.playback.state(),processing=self.engine.state(),experiment=value)
        if value['conditions'].get('profile')!=default_profile():
            raise ValueError('Этот профиль больше не поддерживается. Сохраните сцену заново.')
        with self.playback.lock:
            self.playback.start('local',value['conditions']['source']['path'],target='browser',owner=owner)
            job=self.playback.job
            with self.engine.lock:expected=self.engine.current or '-'
        value=self.engine.experiment_start(identifier,expected_session=expected);sid=value['execution']['session_id']
        with self.playback.lock:
            if self.playback.job is not job or job['cancelled'].is_set():
                try:self.engine.request('POST','/api/v1/sessions/'+sid+'/close',{})
                finally:
                    if self.engine.experiments.sid==sid:self.engine.experiments.close()
                raise ValueError('Источник изменился во время запуска опыта.')
            with self.engine.lock:
                self.engine.current=sid;self.engine.source_id=job['view']['id'];self.engine.command_seq=0
            return dict(playback=self.playback.state(),processing=self.engine.state(),experiment=value)

    def lookahead(self,identifier,value,owner):
        with self.playback.lock:
            job=self.playback.job
            if not job or job['view'].get('owner')!=owner or job['cancelled'].is_set():raise ValueError('Опыт принадлежит другой вкладке.')
        prepared=self.engine.experiment_get(identifier)
        sid=prepared['execution']['session_id'] if prepared['execution'] else None
        with self.playback.lock:
            if self.playback.job is not job or job['cancelled'].is_set() or sid!=self.engine.current:raise ValueError('Этот опыт не является текущим просмотром.')
            return self.engine.experiment_lookahead(sid,value)
