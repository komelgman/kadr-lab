"""Publish only decoded, permitted samples of the selected local track."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import threading
import uuid
from engine.shared.source_identity import signature

RATE = 44100
WIDTH = 8


def decoder(client, source, start, end):
    """Use the configured media environment. The desktop shell has no AV dependencies."""
    config = client.root / 'engine-runtime.json'
    python = client.configuration()['python'] if config.is_file() else sys.executable
    probe = """import sys, json, av, imageio_ffmpeg
with av.open(sys.argv[1]) as f:
    tracks=list(f.streams.audio)
    default=next((t for t in tracks if t.metadata.get('language','und') not in ('ru','rus','und')),tracks[0])
    print(json.dumps([imageio_ffmpeg.get_ffmpeg_exe(),[t.index for t in tracks],default.index]))
"""
    options = dict(creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        result = subprocess.run([python,'-B','-X','utf8','-c',probe,source['path']],
                                timeout=15, check=True, **options)
        binary, indices, default = json.loads(result.stdout)
        index = source.get('audio_stream_index')
        if index is None:
            index = default
        if index not in indices:
            raise ValueError('Дорожка отсутствует в видео.')
        args = [binary, '-nostdin', '-v','error','-ss',str(start/RATE),'-i',source['path'],
                '-map',f'0:{index}','-vn','-sn','-t',str((end-start)/RATE),
                '-ac','2','-ar',str(RATE),'-f','f32le','pipe:1']
        return index, subprocess.Popen(args, **options)
    except (OSError, subprocess.SubprocessError):
        raise ValueError('Не удалось прочитать исходную дорожку.') from None


class Feed:
    def __init__(self, client, folder, conditions):
        self.source = conditions['source']
        self.scene = conditions['range']
        self.first = math.ceil(self.scene['from_s'] * RATE)
        self.last = math.floor(self.scene['to_s'] * RATE)
        self.cursor = self.first
        self.limit = self.first
        self.proven_until = self.first
        self.cancelled = False
        self.changed = threading.Condition()
        self.path = folder / (uuid.uuid4().hex + '.f32le')
        self.path.touch(exist_ok=False)
        self.track, self.process = decoder(client, self.source, self.first, self.last)
        self.thread = threading.Thread(target=self.produce, name='lab-pcm', daemon=True)
        self.thread.start()

    def descriptor(self):
        return dict(kind='pcm_stream', path=str(self.path.resolve()), start_s=self.scene['from_s'],
                    end_s=self.scene['to_s'], audio_stream_index=self.track,
                    video_signature=self.source['signature'])

    def advance(self, position, seconds):
        with self.changed:
            self.limit = min(self.last, math.floor((position+seconds)*RATE))
            self.changed.notify_all()

    def produce(self):
        pending = b''
        try:
            with self.path.open('ab', buffering=0) as target:
                while self.cursor < self.last:
                    # One sample retained privately proves the file continues past the grant.
                    if not pending:
                        pending=self.process.stdout.read(WIDTH)
                        if len(pending)!=WIDTH:
                            raise ValueError('Вход оборвался.')
                    self.proven_until=self.cursor+len(pending)//WIDTH
                    with self.changed:
                        self.changed.wait_for(lambda: self.cancelled or self.limit > self.cursor)
                        if self.cancelled:
                            return
                        count = min(RATE, self.limit-self.cursor)
                    if len(pending)<count*WIDTH:
                        pending += self.process.stdout.read(count * WIDTH-len(pending))
                        if not pending or len(pending)%WIDTH:
                            raise ValueError('Вход оборвался.')
                    if list(signature(Path(self.source['path']))) != self.source['signature']:
                        raise ValueError('Источник изменился.')
                    with self.changed:
                        if self.cancelled:
                            return
                        size = min(len(pending), max(0,self.limit-self.cursor)*WIDTH)
                        if size:
                            if target.write(pending[:size]) != size:
                                raise OSError('Неполная запись.')
                            self.cursor += size//WIDTH
                            pending = pending[size:]
            if self.process.wait(timeout=5):
                raise ValueError('Декодирование не завершилось.')
            self.path.with_suffix('.done').touch()
        except (OSError, ValueError, subprocess.SubprocessError):
            if not self.cancelled:
                self.path.with_suffix('.error').touch()
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()

    def close(self):
        with self.changed:
            self.cancelled = True
            self.changed.notify_all()
        if self.process.poll() is None:
            self.process.kill()
        self.thread.join(timeout=5)
        for suffix in ('.f32le','.done','.error'):
            try:
                self.path.with_suffix(suffix).unlink(missing_ok=True)
            except PermissionError:
                pass
