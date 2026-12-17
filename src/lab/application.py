"""Compose the laboratory's scenario services; no audio inference runs here."""
from pathlib import Path
import secrets
from lab.adapters.engine import EngineClient
from lab.features.settings.store import Settings
from lab.features.settings import commands as settings_commands
from lab.features.history import commands as history_commands
from lab.features.experiments import commands as experiment_commands
from lab.features.playback.service import PlaybackSession
from lab.features.playback.managed import ManagedTorrServer
from lab.features.processing.service import Processing
from lab.features.experiments.service import Experiments
from lab.features.evaluation.commands import Evaluations
from lab.features.subtitles.service import Subtitles

ROOT=Path(__file__).resolve().parent.parent

class Application:
    def __init__(self,data_dir,root=ROOT):
        self.data_dir=Path(data_dir);self.data_dir.mkdir(parents=True,exist_ok=True)
        self.settings=Settings(self.data_dir/'settings.json',Path(root)/'bin/mpv.exe')
        self.engine=EngineClient(self.data_dir/'engine',root)
        self.torrserver=ManagedTorrServer(self.settings)
        self.playback=PlaybackSession(self.settings,self.engine,self.torrserver)
        self.torrserver.on_loss=self.playback.lost_torrserver
        self.processing=Processing(self.playback,self.engine)
        self.subtitles=Subtitles(self.playback,self.engine)
        self.experiments=Experiments(self.playback,self.engine)
        self.evaluation=Evaluations(self.data_dir/'evaluation',lambda:self.engine,self.playback)
        self.token=secrets.token_urlsafe(32)
        self.lock=self.playback.lock

    @property
    def job(self):return self.playback.job

    def state(self):return self.playback.state()
    def start(self,kind,source,target='mpv',owner=None):return self.playback.start(kind,source,target,owner)
    def stop(self,job_id=None):return self.playback.stop(job_id)
    def publish(self,job,**values):return self.playback.publish(job,**values)
    def choose(self,job_id,index):return self.playback.choose(job_id,index)

    def dispatch(self,action,args):
        if action.startswith('subtitles/'):return self.subtitles.dispatch(action,args)
        if action.startswith('evaluation/'):return self.evaluation.dispatch(action,args)
        if action.startswith('experiments/'):
            if action=='experiments/start':return self.experiments.start(args.get('experiment_id'),args.get('owner'))
            if action=='experiments/state':return self.experiments.state(args.get('experiment_id'))
            if action=='experiments/lookahead':return self.experiments.lookahead(args.get('experiment_id'),args.get('lookahead_s'),args.get('owner'))
            return experiment_commands.dispatch(self.engine,action,args,self.settings)
        if action in {'settings/save','settings/revoke'}:
            with self.torrserver.lock:
                before=self.settings.read(public=True)['torrserver_mode']
                saved=self.settings.revoke() if action=='settings/revoke' else self.settings.save(args)
                if before!=saved['torrserver_mode']:
                    with self.lock:
                        job=self.job
                        affected=job and job['view']['kind']=='torrent' and job['config'].get('torrserver_mode')==before
                    self.torrserver.stop()
                    if affected:self.stop(job['view']['id'])
                return saved
        if action in {'settings','settings/check'}:
            return settings_commands.dispatch(self.settings,action,args)
        if action=='workflows' or action.startswith('history/'):
            return history_commands.dispatch(self.engine,action,args)
        if action.startswith(('processing/','watch/')):
            return self.processing.dispatch(action,args)
        return self.playback.dispatch(action,args)
