"""Read the published field-level reference and explicitly registered media variants."""
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re


def packed(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def sha256(value):
    return hashlib.sha256(value).hexdigest()


def number(value):
    return type(value) in (int,float) and math.isfinite(value)


def valid_hash(value):
    return isinstance(value,str) and re.fullmatch('[0-9a-f]{64}',value) is not None


def parse(data):
    def invalid(_):raise ValueError('Недопустимое число в разметке.')
    return json.loads(data.decode('utf-8-sig'),parse_constant=invalid)


class GoldenRelease:
    def __init__(self, root):
        self.root=Path(root).resolve()
        self.hashes={}
        try:
            raw=(self.root/'manifest.json').read_bytes();self.manifest=parse(raw)
            self.manifest_sha256=sha256(raw)
            if not self.manifest.get('dataset_id') or not self.manifest.get('edition'):
                raise ValueError('В манифесте отсутствует идентификатор выпуска.')
            entries=self.manifest['files']
            self.files={entry['path']:entry for entry in entries}
            if len(self.files)!=len(entries):raise ValueError('Повтор пути в манифесте.')
            for path,entry in self.files.items():
                self.path(path)
                if not valid_hash(entry.get('sha256')) or type(entry.get('bytes')) is not int or entry['bytes']<0:
                    raise ValueError('Некорректный отпечаток файла выпуска.')
            self.inputs=self.unique(self.read_json('dataset/inputs.json'))
            self.reference=self.read_lines('dataset/reference.jsonl')
            self.unique(self.reference)
            if self.hashes['dataset/reference.jsonl']!=self.manifest['reference_sha256']:
                raise ValueError('Контрольная сумма эталона не совпала с манифестом.')
            self.events=self.read_lines('dataset/events.jsonl');self.unique(self.events)
            self.annotations=self.unique(self.read_lines('dataset/metrics/annotations.jsonl'))
            self.media=self.read_json('media/index.json')
            self.video_checks=self.read_json('VIDEO-CHECKS.json')
            self.variants={clip:self.media_variants(clip,source) for clip,source in self.inputs.items()}
            for row in self.reference:
                source=self.inputs[row['clip_id']]
                start,end=row['start_seconds'],row['end_seconds']
                if not number(start) or not number(end) or start<0 or end<=start or end>source['duration_seconds']+.01:
                    raise ValueError('Некорректный интервал эталона.')
                offset=source['source_start_seconds']
                if any(not number(row[k]) or abs(row[k]-value-offset)>.002 for k,value in (
                        ('source_start_seconds',start),('source_end_seconds',end))):
                    raise ValueError('Время исходника не соответствует времени клипа.')
                if row['id'] not in self.annotations:raise ValueError('Нет допуска метрик для реплики.')
        except (OSError,KeyError,TypeError,UnicodeError,json.JSONDecodeError) as error:
            raise ValueError('Не удалось проверить опубликованный Golden Dataset.') from None

    def path(self, relative):
        if not isinstance(relative,str) or '\\' in relative:
            raise ValueError('Некорректный путь в манифесте.')
        part=PurePosixPath(relative)
        if part.is_absolute() or '..' in part.parts or ':' in relative:
            raise ValueError('Путь выходит за пределы выпуска.')
        path=(self.root/relative).resolve()
        if not path.is_relative_to(self.root):raise ValueError('Путь выходит за пределы выпуска.')
        return path

    def read(self, relative):
        entry=self.files.get(relative)
        if entry is None:raise ValueError('Файл отсутствует в манифесте.')
        data=self.path(relative).read_bytes();actual=sha256(data)
        if len(data)!=entry['bytes'] or actual!=entry['sha256']:
            raise ValueError('Контрольная сумма файла Golden Dataset не совпала.')
        self.hashes[relative]=actual
        return data

    def read_json(self, relative):return parse(self.read(relative))

    def read_lines(self, relative):
        return [parse(line) for line in self.read(relative).splitlines() if line.strip()]

    @staticmethod
    def unique(rows):
        result={}
        for row in rows:
            uid=row['id']
            if not isinstance(uid,str) or not uid or uid in result:raise ValueError('Повтор или отсутствие ID в выпуске.')
            result[uid]=row
        return result

    def media_variants(self, clip, source):
        duration=source['duration_seconds'];offset=source['source_start_seconds']
        if not number(duration) or duration<=0 or not number(offset) or offset<0:
            raise ValueError('Некорректное время клипа.')
        original=source['media'];entry=self.files.get(original)
        if entry is None or entry['sha256']!=source.get('media_sha256'):
            raise ValueError('Источник клипа не закреплён в манифесте.')
        settings=self.video_checks['settings']
        if settings.get('copyts') is not True or settings.get('audio')!='copy':
            raise ValueError('Не подтверждено сохранение звука и шкалы времени.')
        checks={item['path']:item for item in self.video_checks['files']}
        registered=[('original',original)]
        preview=self.media[clip]['video']
        if preview!=original:registered.append(('preview',preview))
        result=[]
        for kind,path in registered:
            item=checks.get(path);entry=self.files.get(path)
            if item is None or entry is None or item.get('output_sha256')!=entry['sha256']:
                raise ValueError('Медиавариант не имеет проверенного отпечатка.')
            proof=item['checks'];streams=proof['audio_streams']
            if len(streams)!=1 or any(proof.get(key) is not True for key in (
                    'audio_packets_identical','audio_timestamps_identical','decoded_audio_identical')):
                raise ValueError('Не подтверждена звуковая дорожка медиаварианта.')
            for key in ('maximum_video_pts_delta_seconds','duration_delta_seconds'):
                if not number(proof.get(key)) or abs(proof[key])>.002:
                    raise ValueError('Медиавариант изменяет шкалу времени.')
            track=streams[0];start=track.get('playback_start_seconds');length=track.get('playback_duration_seconds')
            if (track.get('type')!='audio' or type(track.get('index')) is not int or
                    not number(track.get('sample_rate')) or track['sample_rate']<=0 or
                    not number(track.get('channels')) or track['channels']<=0 or
                    not number(start) or abs(start)>.05 or
                    (length is not None and (not number(length) or abs(length-duration)>.1))):
                raise ValueError('Звук медиаварианта не согласован с клипом.')
            result.append(dict(kind=kind,path=str(self.path(path)),relative_path=path,sha256=entry['sha256'],
                               audio_stream_index=track['index'],audio_codec=track.get('codec'),
                               duration_s=duration,time_offset_s=0))
        return result

    def scenes(self):
        return [dict(clip_id=clip,source_path=str(self.path(source['media'])),source_sha256=source['media_sha256'],
                     duration_s=source['duration_seconds'],source_start_seconds=source['source_start_seconds'],
                     reference_sha256=self.manifest['reference_sha256'],dataset_id=self.manifest['dataset_id'],
                     edition=self.manifest['edition'],variants=self.variants[clip])
                for clip,source in sorted(self.inputs.items())]
