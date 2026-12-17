"""Adapt the shared continuous session to MPV IPC, retaining user intent across buffering."""
import threading
import time
from lab.features.processing.mpv_status import PlayerStatus, TOGGLE

class MPVWatch:
    def __init__(self,player,engine,source_id,cancelled,publish,start_thread=True):
        self.player,self.engine,self.source_id,self.cancelled,self._publish=player,engine,source_id,cancelled,publish
        self.lock=threading.RLock();self.stopping=threading.Event();self.mode='mix';self.intent=True;self.held=True
        self.monitor=None
        self.initial_audio=None
        self.url=None;self.external_id=None;self.attached=False;self.expected_pause=True;self.expected_seek=None
        initial=player.snapshot();self.seek_seen=initial.get('seek_count',0);self.last_pause=initial.get('pause',True)
        self.pending_seek=None;self.pending_seek_at=0
        self.last_position=initial.get('time-pos') or 0;self.last_tick=time.monotonic();self.last_sync=0;self.state={}
        self.overlay=PlayerStatus(player)
        self.toggle_seen=initial.get(TOGGLE) or 0
        self.thread=threading.Thread(target=self.run,daemon=True)
        if start_thread:self.thread.start()
    def publish(self,**values):
        self._publish(**values)
        self.overlay.update(self.state,self.mode,values['dub_waiting'])
    def command(self,args):return self.player.command(args)
    def pause(self,value):
        if self.player.snapshot().get('pause')!=value:
            self.expected_pause=value;self.command(['set_property','pause',value])
    def capture_pause(self,snapshot):
        paused=bool(snapshot.get('pause'))
        if self.expected_pause is not None:
            actual=self.command(['get_property','pause'])
            if type(actual) is bool:paused=actual
            if paused!=self.expected_pause:self.intent=not paused
            self.expected_pause=None
        elif paused!=self.last_pause and not self.held:self.intent=not paused
        self.last_pause=paused
        return paused
    def original_id(self,state,snapshot):
        index=state.get('audio_stream_index')
        tracks=[t for t in snapshot.get('track-list',[]) if t.get('type')=='audio' and not t.get('external')]
        chosen=next((t for t in tracks if t.get('ff-index')==index),None)
        return chosen.get('id') if chosen else (tracks[0]['id'] if tracks else 'auto')
    def detach(self,state):
        snapshot=self.player.snapshot()
        self.command(['set_property','aid',self.original_id(state,snapshot)])
        self.command(['set_property','audio-delay',0])
        direct=self.engine.connection['url']+(self.url[len('/engine'):] if self.url and self.url.startswith('/engine/') else self.url or '')
        external=[t['id'] for t in snapshot.get('track-list',[]) if t.get('external') and t.get('external-filename') in (self.url,direct)]
        for track in external:self.command(['audio-remove',track])
        self.url=None;self.external_id=None;self.attached=False
    def request(self,values):
        with self.lock:
            if self.stopping.is_set():raise ValueError('Управление этим просмотром завершено.')
            if 'paused' in values:self.intent=not values['paused']
            discontinuity=values.get('action') in ('seek','select_audio_stream')
            if discontinuity:
                if self.monitor:self.monitor.reset()
                self.pause(True)
            state=self.engine.playback(values,source_id=self.source_id);self.state=state
            if discontinuity:
                self.detach(state);self.held=self.mode=='mix'
            if 'rate' in values:self.command(['set_property','speed',values['rate']])
            if values.get('action')=='seek':
                self.expected_seek=values['position_s'];self.command(['seek',values['position_s'],'absolute+exact'])
                self.seek_seen=self.player.snapshot().get('seek_count',self.seek_seen)
            if self.mode=='original':self.pause(not self.intent)
            elif not self.intent:self.held=False;self.pause(True)
            elif values.get('paused') is False:self.held=True
            self.publish(dub_mode=self.mode,dub_waiting=self.held,dub_message='Ожидание озвучки…' if self.held else '')
            return state
    def set_mode(self,mode):
        if mode not in ('mix','original'):raise ValueError('Выберите оригинал или русскую озвучку.')
        with self.lock:
            self.capture_pause(self.player.snapshot())
            if self.monitor:self.monitor.reset()
            self.mode=mode
            state=self.engine.state();self.state=state
            self.pause(True);self.detach(state)
            if mode=='original':self.held=False;self.pause(not self.intent)
            else:self.held=True
            self.publish(dub_mode=self.mode,dub_waiting=self.held,dub_message='Ожидание озвучки…' if self.held else '')
            return state
    def tick(self):
        with self.lock:
            if self.cancelled.is_set() or self.stopping.is_set():return
            state=self.engine.state()
            if not state.get('continuous'):
                self.overlay.clear()
                return
            if not self.state:
                self.intent=not state.get('playback',{}).get('paused',False)
            self.state=state
            snapshot=self.player.snapshot();now=time.monotonic();position=snapshot.get('time-pos') or 0
            rate=snapshot.get('speed') or 1;paused=bool(snapshot.get('pause'));seek=snapshot.get('seek_count',0)
            toggle=snapshot.get(TOGGLE) or 0
            if toggle!=self.toggle_seen:
                self.toggle_seen=toggle
                self.set_mode('original' if self.mode=='mix' else 'mix')
                return
            self.capture_pause(snapshot)
            if seek!=self.seek_seen:
                if self.monitor:self.monitor.reset()
                self.seek_seen=seek;self.pending_seek=seek;self.pending_seek_at=now
            if self.pending_seek is not None:
                actual=self.command(['get_property','time-pos'])
                if type(actual) in (int,float):position=actual
                # MPV can notify seek before the observer's clock changes.
                if abs(position-self.last_position)>.001 or now-self.pending_seek_at>=.3:
                    self.pending_seek=None
                    if self.expected_seek is not None and abs(position-self.expected_seek)<.025:self.expected_seek=None
                    else:state=self.request(dict(action='seek',position_s=position,rate=rate,paused=not self.intent))
            self.last_position=position;self.last_tick=now
            # Embedded and external track identities have separate meanings.
            selected=next((t for t in snapshot.get('track-list',[]) if t.get('type')=='audio' and t.get('id')==snapshot.get('aid')),None)
            if selected and not selected.get('external'):
                index=selected.get('ff-index')
                if type(index) is int and index!=state.get('audio_stream_index'):
                    state=self.request(dict(action='select_audio_stream',audio_stream_index=index,position_s=position,rate=rate,paused=not self.intent))
                elif self.attached and self.mode=='mix':self.set_mode('original');state=self.state
            if now-self.last_sync>.5:
                state=self.engine.playback(dict(position_s=position,rate=rate,paused=not self.intent),source_id=self.source_id);self.last_sync=now
            self.state=state
            if self.mode=='original':
                self.held=False;self.pause(not self.intent)
                self.publish(dub_mode='original',dub_waiting=False,dub_message='Воспроизводится выбранная исходная дорожка.',dub_ready_until=state.get('ready_until_s',position));return
            ready=state.get('ready_until_s',position)-position
            duration=state.get('source_duration_s',position+1)
            complete=state.get('ready_until_s',0)>=duration-.5/44100
            threshold=min(rate,max(0,duration-position))
            failed=state.get('state')=='failed'
            desired=state.get('audio_url')
            if self.url and desired!=self.url:self.pause(True);self.detach(state);self.held=True
            # V5 can publish background up to the first word while the
            # corresponding speech is still blocked on the media worker.
            schedule=state.get('scheduling') or {}
            # Freeze the first observed analysis boundary for this generation.
            # Preparation can run ahead of publication, even for silence.
            generation=(state.get('session_id'),state.get('generation'))
            start=state.get('audio_start_s',position)
            analyzed=schedule.get('analyzed_until_s',start)
            if self.initial_audio is None or self.initial_audio[0]!=generation:
                self.initial_audio=(generation,None)
            if self.initial_audio[1] is None and analyzed>start:
                self.initial_audio=(generation,analyzed)
            prefix_only=(not complete and schedule.get('policy')=='react_v5'
                         and not state.get('utterances') and state.get('waiting_reason')!='source_data'
                         and state.get('ready_until_s',position)+.5/44100<(self.initial_audio[1] or start))
            if not failed and not prefix_only and ready>=threshold and desired and not self.url:
                self.pause(True)
                self.command(['set_property','audio-delay',state.get('audio_start_s',0)])
                direct=self.engine.connection['url']+(desired[len('/engine'):] if desired.startswith('/engine/') else desired)
                # PCM format is fully specified by our WAV header; probing future audio would block startup.
                self.command(['set_property','options/demuxer-lavf-probe-info','no'])
                try:self.command(['audio-add',direct,'select','Русский · Кадр','rus'])
                finally:self.command(['set_property','options/demuxer-lavf-probe-info','auto'])
                self.url=desired;self.added_at=now
            if self.url and self.external_id is None:
                direct=self.engine.connection['url']+(self.url[len('/engine'):] if self.url.startswith('/engine/') else self.url)
                track=next((t for t in self.player.snapshot().get('track-list',[]) if t.get('external-filename')==direct),None)
                if track:
                    self.external_id=track['id'];self.command(['set_property','aid',self.external_id]);self.attached=True
                elif now-self.added_at>15:raise ValueError('MPV не смог подключить русскую дорожку.')
            waiting=failed or self.external_id is None or (not complete and ready<.15*rate)
            if waiting:self.held=True;self.pause(True)
            elif self.held and ready>=threshold:self.held=False;self.pause(not self.intent)
            elif not self.intent:self.pause(True)
            message=state.get('message','Готовим озвучку…') if waiting else 'Русская дорожка с исходным фоном.'
            self.publish(dub_mode='mix',dub_waiting=waiting,dub_message=message,dub_ready_until=state.get('ready_until_s',position))
            if self.monitor and self.pending_seek is None:
                self.monitor.observe(now,state,snapshot,self.intent,self.held)
    def run(self):
        while not self.stopping.wait(.15) and not self.cancelled.is_set():
            try:self.tick()
            except (OSError,ValueError) as error:
                if not self.stopping.is_set() and not self.cancelled.is_set():
                    try:self.pause(True)
                    except (OSError,ValueError):pass
                    self.state=dict(self.state,state='failed')
                    self.publish(dub_mode=self.mode,dub_waiting=True,dub_message=str(error))
                return
    def close(self,restore=False):
        self.stopping.set()
        if restore:
            try:
                with self.lock:self.detach(self.state);self.pause(not self.intent)
            except (OSError,ValueError):pass
        if self.thread.is_alive() and threading.current_thread() is not self.thread:self.thread.join(timeout=2)
        if self.monitor:self.monitor.close()
        if restore:self.overlay.clear()
