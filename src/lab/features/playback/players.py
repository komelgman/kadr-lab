"""MPV process and IPC transport."""
import json,re,subprocess,time,uuid
from pathlib import Path
from lab.features.settings.store import mpv_path
from lab.features.playback.sources import Cancelled,check_cancelled

class MPV:
    """A monitored player with serialized IPC writes and independently received replies."""
    def __init__(self,config):
        import threading
        self.binary=mpv_path(config['mpv_path']);self.process=None;self.stream=None
        self.lock=threading.RLock();self.command_lock=threading.RLock();self.connected=threading.Event();self.requests={};self.next_request=0;self.pipe=None
        self.paused_at=config.get('paused_at_s')
        self.values={'seek_count':0}
    def snapshot(self):
        import copy
        with self.lock:return copy.deepcopy(self.values)
    def command(self,values,wait=True,timeout=8):
        if not self.connected.wait(timeout=2):raise ValueError('Канал управления MPV ещё не готов.')
        with self.lock:
            if self.process is None or self.process.poll() is not None:raise ValueError('MPV завершился.')
            self.next_request+=1;request_id=self.next_request
        body=(json.dumps(dict(command=values,request_id=request_id),ensure_ascii=False)+'\n').encode('utf-8')
        if not wait:
            # Startup observation commands are sent before the monitor starts reading.
            self.stream.write(body);return None
        # A synchronous Windows pipe handle cannot read and write concurrently when
        # playback is paused. Each command uses its own client connection instead.
        import ctypes
        import msvcrt
        from ctypes import wintypes
        with self.command_lock:
            try:
                with open(self.pipe,'r+b',buffering=0) as connection:
                    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
                    kernel.SetNamedPipeHandleState.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD),ctypes.c_void_p,ctypes.c_void_p]
                    kernel.SetNamedPipeHandleState.restype=wintypes.BOOL
                    mode=wintypes.DWORD(1)  # PIPE_NOWAIT: enforce the command deadline.
                    if not kernel.SetNamedPipeHandleState(msvcrt.get_osfhandle(connection.fileno()),ctypes.byref(mode),None,None):
                        raise OSError(ctypes.get_last_error(),'Не удалось настроить канал MPV.')
                    deadline=time.monotonic()+timeout;sent=0;pending=b''
                    while time.monotonic()<deadline:
                        if self.process.poll() is not None:raise ValueError('MPV завершился.')
                        try:
                            if sent<len(body):sent+=connection.write(body[sent:]) or 0
                            else:
                                chunk=connection.read(65536)
                                if chunk:pending+=chunk
                                while b'\n' in pending:
                                    line,pending=pending.split(b'\n',1);response=json.loads(line)
                                    if response.get('request_id')!=request_id:continue
                                    if response.get('error')!='success':raise ValueError('MPV отклонил команду: '+str(response.get('error')))
                                    return response.get('data')
                        except OSError as error:
                            if getattr(error,'winerror',None) not in (232,):raise
                        time.sleep(.01)
                    raise ValueError('MPV не ответил на команду вовремя.')
            except OSError:raise ValueError('Канал управления MPV закрыт.') from None
    def stop(self):
        process=self.process
        if process and process.poll() is None:
            try:process.terminate()
            except OSError:pass
    def play(self,source,headers,cancelled,update):
        check_cancelled(cancelled)
        pipe=r'\\.\pipe\kadr-lab-'+uuid.uuid4().hex
        self.pipe=pipe
        # Keep MPV's normal user interface (including uosc). The lab owns resume and audio.
        overlay=Path(__file__).with_name('kadr_translation.lua')
        args=[self.binary,'--script='+str(overlay),'--save-position-on-quit=no','--idle=yes','--force-window=yes','--keep-open=no',
              '--resume-playback=no','--input-ipc-server='+pipe,'--title=Кадр · лаборатория','--cache=yes',
              '--cache-pause=yes','--cache-pause-initial=yes','--cache-pause-wait=2','--cache-secs=30','--demuxer-max-bytes=128MiB']
        if self.paused_at is not None:
            args.extend(['--pause=yes',f'--start={self.paused_at:.6f}'])
        try:self.process=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                           creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except OSError:raise ValueError('Не удалось запустить MPV. Проверьте исполняемый файл.') from None
        stream=None
        try:
            for _ in range(100):
                check_cancelled(cancelled)
                if self.process.poll() is not None:raise ValueError('MPV завершился до начала воспроизведения.')
                try:stream=open(pipe,'r+b',buffering=0);break
                except OSError:cancelled.wait(.1)
            if stream is None:raise ValueError('MPV не открыл канал управления.')
            with stream:
                self.stream=stream;self.connected.set()
                if headers:self.command(['set_property','http-header-fields',[k+': '+v for k,v in headers.items()]],wait=False)
                properties=['time-pos','duration','pause','speed','paused-for-cache','demuxer-cache-duration','aid','track-list','audio-delay','audio-pts','user-data/kadr-lab-toggle']
                for i,prop in enumerate(properties):self.command(['observe_property',i,prop],wait=False)
                self.command(['loadfile',source,'replace'],wait=False)
                loaded=False;pending=b''
                while self.process.poll() is None:
                    check_cancelled(cancelled);chunk=stream.read(65536)
                    if not chunk:break
                    pending+=chunk
                    while b'\n' in pending:
                        line,pending=pending.split(b'\n',1);message=json.loads(line)
                        if 'request_id' in message:
                            with self.lock:
                                request=self.requests.get(message['request_id'])
                                if request:request['response']=message;request['event'].set()
                            continue
                        event=message.get('event')
                        if event=='file-loaded':loaded=True
                        elif event=='property-change':
                            with self.lock:self.values[message.get('name')]=message.get('data')
                        elif event=='seek':
                            with self.lock:self.values['seek_count']+=1
                        elif event=='end-file':
                            if message.get('reason')=='error':raise ValueError('MPV не смог прочитать видео. Проверьте файл или доступность потока.')
                            update(stage='ended',message='Просмотр завершён.');return
                        values=self.snapshot()
                        stage='buffering' if values.get('paused-for-cache') else ('paused' if loaded and values.get('pause') else 'playing' if loaded else 'starting')
                        labels=dict(starting='MPV открывает видео…',buffering='Ожидание данных видео…',paused='Воспроизведение на паузе.',playing='Воспроизводится исходное видео.')
                        update(stage=stage,message=labels[stage],position=values.get('time-pos') or 0,duration=values.get('duration') or 0,
                               buffered=values.get('demuxer-cache-duration') or 0,rate=values.get('speed') or 1,paused=bool(values.get('pause')),
                               selected_audio=values.get('aid'),audio_tracks=values.get('track-list') or [],audio_delay=values.get('audio-delay') or 0,
                               audio_pts=values.get('audio-pts'),seek_count=values.get('seek_count',0))
                check_cancelled(cancelled)
                if not loaded:raise ValueError('MPV завершился до открытия видео.')
                update(stage='ended',message='Окно MPV закрыто.')
        except (OSError,EOFError):
            check_cancelled(cancelled)
            if self.process.poll() is not None and self.process.returncode==0:update(stage='ended',message='Окно MPV закрыто.')
            else:raise ValueError('Соединение с MPV прервалось.') from None
        finally:
            self.connected.clear()
            with self.lock:
                self.stream=None
                for request in self.requests.values():request['event'].set()
            self.stop()
            try:self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(timeout=3)
