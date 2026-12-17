"""Delegate acquisition to the engine; preserve playback ownership across slow I/O."""
import json
import re
from pathlib import Path
from engine.shared.source_identity import signature
from lab.adapters.picker import select_file

def sample_subtitles(video):
    """Offer local SRT files for indexed samples without consulting reference labels."""
    media=video.parent.parent
    if media.name!='media':
        return []
    clip=video.parent.name
    index=media/'index.json'
    folder=media.parent/'subtitles'/clip
    try:
        if not index.is_file() or index.resolve()!=index or folder.resolve()!=folder:
            return []
        if index.stat().st_size>4*1024*1024:
            return []
        entry=json.loads(index.read_text(encoding='utf-8-sig'))[clip]
        if entry['video']!=video.relative_to(media.parent).as_posix():
            return []
        items=[]
        for path in folder.glob('*.srt'):
            match=re.fullmatch(r'([a-z]{2})(?:-[a-f0-9]{10})?',path.stem)
            if match and path.is_file() and not path.is_symlink():
                items.append(dict(language=match[1],label=path.name,path=str(path)))
            if len(items)==32:break
        return sorted(items,key=lambda item:item['label'])
    except (OSError,ValueError,KeyError,TypeError):
        return []

class Subtitles:
    def __init__(self,playback,engine):self.playback,self.engine=playback,engine

    def dispatch(self,action,args):
        fields={'subtitles/nearby':{'job','owner'},'subtitles/catalogs':set(),'subtitles/select-file':set(),
            'subtitles/search':{'catalog','title','year','season','episode','languages'},
            'subtitles/prepare':{'job','owner','source','language','offset_s','confirmed'}}
        if action not in fields or set(args)-fields[action]:raise ValueError('Неверная команда субтитров.')
        if action=='subtitles/select-file':return dict(path=select_file('Выберите субтитры — Кадр','Субтитры SRT, VTT, ASS и SSA\0*.srt;*.vtt;*.ass;*.ssa\0\0'))
        if action not in ('subtitles/prepare','subtitles/nearby'):return self.engine.subtitle_request(action.split('/')[1],args)
        with self.playback.lock:
            job=self.playback.job
            if not job or job['view']['id']!=args.get('job') or job['view'].get('owner')!=args.get('owner') or job['cancelled'].is_set() or 'source' not in job:
                raise ValueError('Откройте локальное видео в этой вкладке.')
            source=job['source'];identity=job['file_signature']
            if signature(Path(source))!=identity:raise ValueError('Исходный файл изменился. Откройте видео заново.')
        payload={k:v for k,v in args.items() if k not in ('job','owner')};payload['video_path']=str(source)
        result=self.engine.subtitle_request(action.split('/')[1],payload)
        if action=='subtitles/nearby':
            result['items'].extend(sample_subtitles(Path(source)))
        with self.playback.lock:
            if self.playback.job is not job or job['cancelled'].is_set() or signature(Path(source))!=identity:
                raise ValueError('Видео изменилось во время подготовки. Выберите субтитры заново.')
        return result
