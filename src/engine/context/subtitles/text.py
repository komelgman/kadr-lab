"""Small, bounded SRT/WebVTT parser. Never interprets subtitle text as markup."""
from dataclasses import dataclass
import re
from typing import TypedDict
from engine.context.subtitles.annotations import annotated,ass_events

MAX_BYTES=4*1024*1024

class CuePart(TypedDict,total=False):
    text:str
    speaker:str
    label_source:str
    voice_class:list[str]
    language:str
    start_s:float
    directions:list[str]


class CueAnnotations(TypedDict,total=False):
    cue_id:str
    speaker:str
    label_source:str
    voice_class:list[str]
    language:str
    directions:list[str]
    emphasis:list[str]
    style:str
    music_marker:bool
    kind:str
    parts:list[CuePart]


@dataclass(frozen=True)
class Cue:
    start_s: float
    end_s: float
    text: str
    annotations: CueAnnotations|None=None
    format: str|None=None

STAMP=r'(?:\d{2,}:)?\d{2}:\d{2}[.,]\d{3}'
TIMING=re.compile(r'^('+STAMP+r')\s+-->\s+('+STAMP+r')(?:\s+[^\n]*)?$')

def seconds(value):
    parts=value.replace(',','.').split(':');numbers=[float(p) for p in parts]
    if len(parts)==2:numbers.insert(0,0)
    if numbers[1]>=60 or numbers[2]>=60:raise ValueError('Неверное время в субтитрах.')
    return numbers[0]*3600+numbers[1]*60+numbers[2]

def parse(data,suffix):
    suffix=suffix.lower()
    if suffix not in ('.srt','.vtt','.ass','.ssa') or not 0<len(data)<=MAX_BYTES:
        raise ValueError('Нужен SRT, VTT, ASS или SSA до 4 МиБ.')
    try:text=data.decode('utf-16' if data[:2] in (b'\xff\xfe',b'\xfe\xff') else 'utf-8-sig')
    except UnicodeError:raise ValueError('Сохраните субтитры в UTF-8 или UTF-16 с BOM.') from None
    text=text.replace('\r\n','\n').replace('\r','\n').strip();cues=[]
    def append(start,end,raw,fields):
        if not 0<=start<end<=86400 or len(raw)>8192 or '\x00' in raw:raise ValueError('Неверные границы или текст строки субтитров.')
        content,metadata=annotated(raw,clock=seconds,**fields)
        if not content or len(content)>2000:raise ValueError('Неверные границы или текст строки субтитров.')
        stamps=[p['start_s'] for p in (metadata or {}).get('parts',[]) if 'start_s' in p]
        if any(not start<=t<end for t in stamps) or stamps!=sorted(stamps):
            raise ValueError('Метка фрагмента выходит за границы реплики.')
        cues.append(Cue(start,end,content,metadata,suffix[1:]))
        if len(cues)>20000:raise ValueError('Слишком много строк субтитров.')
    if suffix in ('.ass','.ssa'):
        for start,end,raw,fields in ass_events(text):append(start,end,raw,fields)
        if not cues:raise ValueError('В файле нет диалогов ASS/SSA.')
        return tuple(sorted(cues,key=lambda c:(c.start_s,c.end_s)))
    for block in re.split(r'\n[ \t]*\n',text):
        lines=block.splitlines()
        if not lines:continue
        if suffix.lower()=='.vtt' and (lines[0].startswith(('WEBVTT','NOTE','STYLE','REGION'))):continue
        index=0 if '-->' in lines[0] else 1
        match=TIMING.fullmatch(lines[index].strip()) if len(lines)>index else None
        if match is None:raise ValueError('Не удалось прочитать временные строки субтитров.')
        start,end=map(seconds,match.groups())
        append(start,end,'\n'.join(lines[index+1:]),dict(vtt=suffix=='.vtt',cue_id=lines[0].strip() if index else ''))
    if not cues:raise ValueError('В файле нет временных строк субтитров.')
    return tuple(sorted(cues,key=lambda c:(c.start_s,c.end_s)))
