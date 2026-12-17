"""Immutable prepared sources, scoped to one verified local media identity."""
from dataclasses import dataclass,asdict
import hashlib,json
from pathlib import Path
from pydantic import ValidationError
from engine.shared.source_identity import signature
from engine.context.subtitles.contracts import PrepareSubtitle,SubtitleOptions,NearbySubtitles
from engine.context.subtitles.text import Cue,MAX_BYTES,parse

def packed(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)

def command(model,payload):
    try:return model.model_validate(payload)
    except ValidationError:raise ValueError('Неверные параметры субтитров.') from None

@dataclass(frozen=True)
class PreparedSubtitle:
    source_id: str
    sha256: str
    language: str
    provider: str
    label: str
    release: str
    video_path: str
    video_signature: tuple
    offset_s: float
    cues: tuple
    def summary(self):
        return dict(source_id=self.source_id,sha256=self.sha256,language=self.language,provider=self.provider,
                    label=self.label,release=self.release,offset_s=self.offset_s,cue_count=len(self.cues),format=self.cues[0].format,
                    labelled_cues=sum(bool((c.annotations or {}).get('speaker') or any(
                        p.get('speaker') for p in (c.annotations or {}).get('parts',[]))) for c in self.cues),
                    from_s=self.cues[0].start_s+self.offset_s,to_s=self.cues[-1].end_s+self.offset_s)

def embedded_item(track):
    from engine.context.subtitles.context import language
    import re
    code = track['language'].lower()
    code = language(code) if re.fullmatch(r'[a-z]{2,3}',code) else 'und'
    title = (' · '+track['title']) if track['title'] else ''
    label = f"Встроенная №{track['stream_index']} · {code} · {track['codec']}{title}"
    return dict(track,language=code,label=label)


class SubtitleService:
    def __init__(self,directory,catalogs=None):
        self.directory=Path(directory);self.directory.mkdir(parents=True,exist_ok=True)
        self.catalogs=catalogs

    def nearby(self,payload):
        """Discover matching sidecars by name only. Preparation still requires confirmation."""
        import re
        from engine.context.subtitles.context import language
        from engine.context.subtitles.catalogs import NAMES
        request=command(NearbySubtitles,payload)
        path=Path(request.video_path)
        if not path.is_absolute() or not path.is_file():raise ValueError('Выберите локальное видео.')
        name=re.compile(re.escape(path.stem)+r'[._ -]([a-z]{2,3})(?:[-_]([a-z]{2}))?(?:[._-](?:sdh|forced|cc))?\.(?:srt|vtt|ass|ssa)',re.I)
        items=[]
        for candidate in path.parent.iterdir():
            match=name.fullmatch(candidate.name)
            if not match or candidate.is_symlink() or not candidate.is_file():continue
            code=language(match[1].lower())
            if code not in NAMES:continue
            if match[2]:code+='-'+match[2].upper()
            items.append(dict(language=code,label=candidate.name,path=str(candidate)))
            if len(items)>=32:break
        return dict(items=sorted(items,key=lambda s:s['label'].casefold()))

    def prepare(self,payload,*,embedded=None):
        request=command(PrepareSubtitle,payload)
        try:
            video=Path(request.video_path).resolve(strict=True)
            if not video.is_file():raise OSError()
            identity=signature(video)
        except OSError:raise ValueError('Видео для привязки субтитров недоступно.') from None
        if request.source.kind=='embedded':
            if embedded is None:raise ValueError('Текстовая дорожка недоступна.')
            track,data,suffix,original_identity=embedded
            if track['stream_index']!=request.source.stream_index or identity!=original_identity:
                raise ValueError('Источник изменился. Выберите дорожку заново.')
            item=embedded_item(track)
            if request.language is not None and request.language!=item['language']:
                raise ValueError('Язык не совпадает с выбранной дорожкой.')
            metadata=dict(language=item['language'],provider='embedded',label=item['label'],release='')
        elif request.source.kind=='file':
            if request.language is None:raise ValueError('Укажите язык локальных субтитров.')
            path=Path(request.source.path)
            if not path.is_absolute():raise ValueError('Выберите полный путь к субтитрам.')
            try:
                with path.open('rb') as stream:data=stream.read(MAX_BYTES+1)
            except OSError:raise ValueError('Файл субтитров недоступен.') from None
            suffix=path.suffix;metadata=dict(language=request.language,provider='file',label=path.name,release='')
        else:
            if self.catalogs is None:raise ValueError('Каталог субтитров не настроен.')
            data,suffix,metadata=self.catalogs.download(request.source.candidate_id)
            if request.language is not None and request.language!=metadata['language']:
                raise ValueError('Язык не совпадает с выбранной записью каталога.')
        cues=parse(data,suffix)
        if any(c.start_s+request.offset_s<0 for c in cues):raise ValueError('Смещение выводит субтитры до начала видео.')
        value=dict(sha256=hashlib.sha256(data).hexdigest(),**metadata,video_path=str(video),video_signature=list(identity),
                   offset_s=request.offset_s,cues=[asdict(c) for c in cues])
        identifier=hashlib.sha256(packed(value).encode()).hexdigest()[:32]
        path=self.directory/(identifier+'.json')
        try:
            with path.open('x',encoding='utf-8') as stream:stream.write(packed(value))
        except FileExistsError:
            if path.read_text(encoding='utf-8')!=packed(value):raise ValueError('Повреждён подготовленный источник субтитров.') from None
        return self.load(identifier).summary()

    def load(self,identifier):
        import re
        if not isinstance(identifier,str) or not re.fullmatch('[a-f0-9]{32}',identifier):raise ValueError('Неверный источник субтитров.')
        try:
            path=self.directory/(identifier+'.json')
            if path.stat().st_size>MAX_BYTES*4:raise ValueError()
            data=json.loads(path.read_text(encoding='utf-8'))
            if hashlib.sha256(packed(data).encode()).hexdigest()[:32]!=identifier:raise ValueError()
            data['cues']=tuple(Cue(**c) for c in data['cues']);data['video_signature']=tuple(data['video_signature'])
            return PreparedSubtitle(source_id=identifier,**data)
        except (OSError,ValueError,TypeError,KeyError):raise ValueError('Подготовленный источник субтитров недоступен или повреждён.') from None

    def bind(self,selection,video):
        options=command(SubtitleOptions,selection)
        from engine.media.pcm import PCMSource
        from engine.shared.source_identity import VideoBinding
        if isinstance(video,(PCMSource,VideoBinding)):
            result=tuple(self.load(i) for i in options.sources)
            if not video.video_signature or any(s.video_signature!=video.video_signature for s in result):
                raise ValueError('Субтитры привязаны к другому видео.')
            return result
        try:path=Path(video).resolve(strict=True);identity=signature(path)
        except OSError:raise ValueError('Видео для субтитров недоступно.') from None
        result=tuple(self.load(i) for i in options.sources)
        if any(s.video_path!=str(path) or s.video_signature!=identity for s in result):
            raise ValueError('Субтитры привязаны к другому или изменившемуся видео. Подготовьте их заново.')
        return result

def bind_job(job,service,selection,video):
    if not selection or selection.get('mode','none')=='none':return
    from engine.shared.errors import APIError
    try:
        options=command(SubtitleOptions,selection).model_dump()
        sources=service.bind(options,video)
    except ValueError as error:raise APIError(str(error),422,'invalid_subtitle_binding') from None
    job.update(subtitle_options=options,subtitle_sources=sources)
    job['view']['subtitles']=dict(mode=options['mode'],access=options['access'],sources=[s.summary() for s in sources])
