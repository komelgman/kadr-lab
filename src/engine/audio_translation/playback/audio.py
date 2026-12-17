"""A seekable PCM timeline that waits for committed samples, never fills holes."""
from pathlib import Path
import math
import struct
import threading
from engine.shared.connection import peer_closed

from engine.shared.audio import RATE
FRAME_BYTES=4

def wave_header(frames):
    size=frames*FRAME_BYTES
    fmt=b'fmt '+struct.pack('<IHHIIHH',16,1,2,RATE,RATE*FRAME_BYTES,FRAME_BYTES,16)
    if size+36<=0xffffffff:
        return b'RIFF'+struct.pack('<I',size+36)+b'WAVE'+fmt+b'data'+struct.pack('<I',size)
    return (b'RF64'+struct.pack('<I',0xffffffff)+b'WAVEds64'+struct.pack('<IQQQI',28,size+72,size,frames,0)
            +fmt+b'data'+struct.pack('<I',0xffffffff))

class GrowingAudio:
    def __init__(self,path,duration):
        if not math.isfinite(duration) or not 0<=duration<=24*3600:raise ValueError('Нужна длительность от 0 до 24 часов.')
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True);self.path.write_bytes(b'')
        self.frames=round(duration*RATE);self.header=wave_header(self.frames)
        self.size=len(self.header)+self.frames*FRAME_BYTES
        self.ready_frames=0;self.condition=threading.Condition();self.closed=False;self.error=''
    def append(self,pcm):
        with self.condition:
            if self.closed:raise InterruptedError()
            if not pcm or len(pcm)%FRAME_BYTES or self.ready_frames+len(pcm)//FRAME_BYTES>self.frames:
                raise ValueError('Неверная длина подготовленного звука.')
            with self.path.open('ab') as stream:stream.write(pcm)
            self.ready_frames+=len(pcm)//FRAME_BYTES;self.condition.notify_all()
    def read(self,offset,count,disconnected=None):
        if offset<0 or count<=0 or offset>=self.size:return b''
        with self.condition:
            if self.closed:raise OSError(self.error or 'Audio generation closed')
            if offset<len(self.header):return self.header[offset:min(len(self.header),offset+count)]
            offset-=len(self.header)
            while offset>=self.ready_frames*FRAME_BYTES:
                if self.closed or self.error:raise OSError(self.error or 'Audio generation closed')
                if disconnected and disconnected():raise OSError('Player disconnected')
                self.condition.wait(.1)
            count=min(count,self.ready_frames*FRAME_BYTES-offset)
            with self.path.open('rb') as stream:stream.seek(offset);return stream.read(count)
    def close(self,error=''):
        with self.condition:self.error=error;self.closed=True;self.condition.notify_all()
