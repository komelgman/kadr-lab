"""Read one selected TorrServer file. Only the range reader handles access credentials."""
import hashlib
import io
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from engine.shared.audio import RATE
from engine.shared.source_identity import signature


@dataclass(frozen=True, repr=False)
class TorrentSource:
    server: str
    torrent_hash: str
    file_index: int
    size: int
    authorization: str | None = field(default=None,repr=False)

    @classmethod
    def from_command(cls, data):
        from engine.shared.errors import APIError
        base = data['server'].rstrip('/')
        try:
            server = urlsplit(base)
            valid = (server.scheme in ('http','https') and server.hostname and
                     server.username is None and server.password is None and
                     (server.port is None or server.port>0) and
                     re.fullmatch(r'[a-zA-Z0-9:/_\[\].-]+',base) and
                     not any(s in ('.','..') for s in server.path.split('/')))
        except ValueError:
            valid = False
        if not valid:
            raise APIError('Некорректный адрес TorrServer.',422,'invalid_source')
        return cls(base,data['torrent_hash'].lower(),data['file_index'],data['size'],data.get('authorization'))

    @property
    def identity(self):
        key=hashlib.sha256(f"{self.torrent_hash}:{self.file_index}".encode()).hexdigest()
        return key,self.size

    @property
    def name(self):
        return f'Видео TorrServer · файл {self.file_index}'


def current_identity(source):
    from engine.media.pcm import PCMSource
    return source.identity if isinstance(source,(TorrentSource,PCMSource)) else signature(Path(source))


class RangeReader(io.RawIOBase):
    """Seekable bounded reads. Never follow redirects or send proxy credentials."""
    def __init__(self, source, check, timeout=10):
        super().__init__()
        self.source,self.check,self.timeout=source,check,timeout
        self.position=0
        self.begin=0
        self.data=b''
        self.window=256*1024
        self.connection=None
        server=urlsplit(source.server)
        self.address=server
        self.path=server.path+'/stream?'+urlencode(dict(link=source.torrent_hash,index=source.file_index,play=''))

    def seekable(self):return True
    def readable(self):return True
    def tell(self):return self.position

    def seek(self, offset, whence=0):
        self._checkClosed()
        self.check()
        bases={0:0,1:self.position,2:self.source.size}
        if whence not in bases or bases[whence]+offset<0:
            raise ValueError('Некорректная позиция потока.')
        self.position=bases[whence]+offset
        return self.position

    def close(self):
        if self.connection is not None:
            self.connection.close()
        self.data=b''
        super().close()

    def _fetch(self):
        self.check()
        if self.data and self.position==self.begin+len(self.data):
            self.window=min(1024*1024,2*self.window)
        else:
            self.window=256*1024
        end=min(self.position+self.window,self.source.size)-1
        headers={'Range':f'bytes={self.position}-{end}','Accept-Encoding':'identity'}
        if self.source.authorization:headers['Authorization']=self.source.authorization
        if self.connection is None:
            transport=HTTPSConnection if self.address.scheme=='https' else HTTPConnection
            self.connection=transport(self.address.hostname,self.address.port,timeout=self.timeout)
        try:
            self.connection.request('GET',self.path,headers=headers)
            with self.connection.getresponse() as response:
                if response.status in (401,403):
                    raise ValueError('TorrServer отказал в доступе к видео.')
                match=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',response.getheader('Content-Range',''))
                if response.status!=206 or not match:
                    raise ValueError('Для перевода нужно чтение диапазонов байтов TorrServer.')
                start,stop,total=map(int,match.groups())
                if total!=self.source.size or start!=self.position or not start<=stop<=end:
                    raise ValueError('TorrServer вернул другой диапазон или изменённый файл.')
                expected=stop-start+1
                if response.getheader('Content-Length') not in (None,str(expected)):
                    raise ValueError('Некорректная длина диапазона TorrServer.')
                data=bytearray()
                deadline=time.monotonic()+self.timeout
                while len(data)<expected:
                    self.check()
                    chunk=response.read1(min(65536,expected-len(data)))
                    if not chunk or time.monotonic()>deadline:
                        raise ValueError('Не удалось дождаться данных TorrServer.')
                    data.extend(chunk)
                self.data,self.begin=bytes(data),start
        except InterruptedError:
            raise
        except (OSError,HTTPException):
            raise ValueError('Не удалось прочитать данные TorrServer. Проверьте доступность раздачи.') from None

    def read(self, size=-1):
        self._checkClosed()
        self.check()
        if not size or self.position>=self.source.size:return b''
        if not self.begin<=self.position<self.begin+len(self.data):self._fetch()
        offset=self.position-self.begin
        data=self.data[offset:] if size<0 else self.data[offset:offset+size]
        self.position+=len(data)
        return data


@contextmanager
def open_container(source, check=lambda:None):
    import av
    if not isinstance(source,TorrentSource):
        with av.open(source,timeout=(5,5)) as container:
            yield container
        return
    # Restrict demux to standalone media, never playlists or nested URLs.
    options=dict(format_whitelist='matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,avi,mpegts,mpeg,asf',
                 protocol_whitelist='pipe',probesize='4194304',analyzeduration='5000000')
    with RangeReader(source,check) as reader:
        try:
            with av.open(reader,options=options) as container:
                yield container
        except InterruptedError:
            raise
        except (OSError,av.error.FFmpegError):
            check()
            raise ValueError('Не удалось декодировать поток TorrServer.') from None


def read_window(source, track, start, end, check):
    """Decode only the requested stream and cut at absolute sample boundaries."""
    import av
    import numpy as np
    first,last=round(start*RATE),round(end*RATE)
    if not 0<=first<last or last-first>60*RATE:
        raise ValueError('Неверная длина окна потока.')
    result=np.zeros((last-first,2),dtype=np.float32)
    with open_container(source,check) as media:
        stream=next((s for s in media.streams.audio if s.index==track),None)
        if stream is None:raise ValueError('В потоке нет выбранной аудиодорожки.')
        origin=(media.start_time or 0)/av.time_base
        if start>0:
            media.seek(round((origin+max(0.,start-.25))*av.time_base),backward=True)
        resampler=av.AudioResampler(format='fltp',layout='stereo',rate=RATE)
        cursor=None
        written=0
        def append(frame):
            nonlocal cursor,written
            if frame.pts is not None:
                at=round((float(frame.pts*frame.time_base)-origin)*RATE)
                # Millisecond-based containers round neighboring packet timestamps.
                if cursor is None or abs(cursor-at)>RATE*.002:cursor=at
            if cursor is None:raise ValueError('В потоке нет временных меток аудио.')
            left,right=max(first,cursor),min(last,cursor+frame.samples)
            if right>left:
                result[left-first:right-first]=frame.to_ndarray()[:,left-cursor:right-cursor].T
                written+=right-left
            cursor+=frame.samples
        for frame in media.decode(stream):
            check()
            for block in resampler.resample(frame):append(block)
            if cursor is not None and cursor>=last:break
        else:
            for block in resampler.resample(None):append(block)
        check()
        if not written or written<last-first-RATE*.5:
            raise ValueError('TorrServer вернул неполный участок звука.')
    return result
