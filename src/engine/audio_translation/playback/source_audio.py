"""Read the selected original container stream on demand, independently of GPU work."""
from collections import OrderedDict
import math
from pathlib import Path
import subprocess
import threading
import time
from engine.audio_translation.playback.audio import RATE, FRAME_BYTES, wave_header

class SourceAudio:
    def __init__(self,source,track,start,end,expected_signature):
        from engine.media.torrserver import TorrentSource
        self.source,self.track,self.start=source if isinstance(source,TorrentSource) else Path(source),track,start
        self.signature=expected_signature;self.frames=round(end*RATE)-round(start*RATE)
        self.header=wave_header(self.frames);self.size=len(self.header)+self.frames*FRAME_BYTES
        self.cancelled=threading.Event();self.lock=threading.Lock();self.cache=OrderedDict()
    def check(self):
        if self.cancelled.is_set():raise OSError('Original audio generation closed')
    def read(self,offset,count,disconnected=None):
        self.check()
        if offset<0 or count<=0 or offset>=self.size:return b''
        if offset<len(self.header):return self.header[offset:min(len(self.header),offset+count)]
        offset-=len(self.header);block_bytes=24*RATE*FRAME_BYTES;index,inside=divmod(offset,block_bytes)
        with self.lock:
            self.check()
            if index not in self.cache:self.cache[index]=self.decode(index,block_bytes,disconnected)
            self.cache.move_to_end(index)
            while len(self.cache)>3:self.cache.popitem(last=False)
            return self.cache[index][inside:inside+count]
    def decode(self,index,block_bytes,disconnected=None):
        from engine.shared.source_identity import signature
        import imageio_ffmpeg
        from engine.media.backends.process_io import read_pcm_window
        self.check()
        expected=min(block_bytes,self.frames*FRAME_BYTES-index*block_bytes)
        begin=self.start+index*24;seconds=expected/(RATE*FRAME_BYTES)
        from engine.media.torrserver import TorrentSource,read_window
        if isinstance(self.source,TorrentSource):
            import numpy as np
            def check_source():
                self.check()
                if disconnected and disconnected():raise InterruptedError()
            try:
                samples=read_window(self.source,self.track,begin,begin+seconds,check_source)
            except ValueError as error:
                raise OSError('Не удалось прочитать исходную дорожку TorrServer.') from error
            return np.clip(np.rint(samples*32768.),-32768,32767).astype('<i2').tobytes()
        if signature(self.source)!=self.signature:raise OSError('Исходный файл изменился.')
        args=[imageio_ffmpeg.get_ffmpeg_exe(),'-nostdin','-hide_banner','-loglevel','error','-ss',str(begin),'-i',str(self.source),
              '-t',str(seconds),'-map',f'0:{self.track}','-vn','-sn','-ac','2','-ar',str(RATE),'-f','s16le','pipe:1']
        process=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        began=time.monotonic()
        def check():
            self.check()
            if disconnected and disconnected():raise OSError('Player disconnected')
            if time.monotonic()-began>20:raise OSError('Не удалось прочитать исходную аудиодорожку вовремя.')
        raw,error=read_pcm_window(process,expected,check)
        self.check()
        if signature(self.source)!=self.signature:raise OSError('Исходный файл изменился.')
        if len(raw)<expected-round(.5*RATE)*FRAME_BYTES:raise OSError('Исходная аудиодорожка вернула неполный звук.')
        return raw[:expected]+b'\0'*max(0,expected-len(raw))
    def close(self):
        self.cancelled.set()
        with self.lock:self.cache.clear()
