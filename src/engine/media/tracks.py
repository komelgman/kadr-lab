"""Local container metadata and one explicitly selected text track. No GPU or OCR."""
from pathlib import Path
import subprocess
import tempfile
from engine.shared.source_identity import signature

FORMATS = {'ass': ('ass','copy'), 'ssa': ('ass','copy'), 'subrip': ('srt','copy'),
           'srt': ('srt','copy'), 'webvtt': ('webvtt','copy'), 'mov_text': ('srt','srt')}
DEMUXERS = 'matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,avi,mpegts'


def local_path(value):
    path = Path(value)
    if not path.is_absolute() or path.suffix.lower() not in {'.mkv','.webm','.mov','.mp4','.m4v','.avi','.ts'}:
        raise ValueError('Нужен локальный видеофайл.')
    if not path.is_file():
        raise ValueError('Видеофайл недоступен.')
    return path.resolve()


def inspect(path):
    import av
    try:
        with av.open(str(path), timeout=(5,5), options={'protocol_whitelist':'file','format_whitelist':DEMUXERS}) as media:
            result = []
            for stream in media.streams.subtitles:
                codec = getattr(stream.codec_context,'name',None)
                if codec not in FORMATS:
                    continue
                meta = stream.metadata
                result.append(dict(stream_index=stream.index,codec=codec,language=meta.get('language','und'),
                                   title=meta.get('title','')[:160],forced=bool(stream.disposition & stream.disposition.forced)))
            return result
    except (OSError, ValueError, av.error.FFmpegError):
        raise ValueError('Не удалось прочитать дорожки контейнера.') from None


def extract(value, index, limit):
    from imageio_ffmpeg import get_ffmpeg_exe
    path = local_path(value)
    identity = signature(path)
    track = next((t for t in inspect(path) if t['stream_index']==index),None)
    if track is None:
        raise ValueError('В контейнере нет выбранной текстовой дорожки.')
    mux, codec = FORMATS[track['codec']]
    suffix = '.vtt' if mux=='webvtt' else '.'+mux
    with tempfile.TemporaryDirectory(prefix='kadr-track-') as temp:
        target = Path(temp)/('track'+suffix)
        args = [get_ffmpeg_exe(),'-nostdin','-v','error','-protocol_whitelist','file',
                '-format_whitelist',DEMUXERS,'-i',str(path),'-map',f'0:{index}',
                '-c:s',codec,'-fs',str(limit+1),'-f',mux,str(target)]
        try:
            subprocess.run(args,check=True,timeout=30,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            with target.open('rb') as f:
                data = f.read(limit+1)
        except (OSError,subprocess.SubprocessError):
            raise ValueError('Не удалось извлечь текстовую дорожку.') from None
    if not 0<len(data)<=limit or signature(path)!=identity:
        raise ValueError('Проверьте размер субтитров и доступность исходного видео.')
    return track, data, suffix, identity
