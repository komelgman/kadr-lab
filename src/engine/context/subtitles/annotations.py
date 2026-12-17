"""Read authored captions as data. No identification of acoustic speakers."""
import html
import re

# Prefixes are weaker evidence than an explicit WebVTT/ASS field.
PREFIX=re.compile(r"^(?:[-–—]\s*)?(?:\[([^\]\n]{1,64})\]|([^\W\d_][\w .'’\-]{0,47})):\s+(.+)$",re.UNICODE)
CUE_TAG=re.compile(r'<(?P<tag>(?:v|lang)(?:\.[^\s>]+)*)\s+(?P<name>[^>]+)>|</(?P<end>v|lang)>|<(?P<time>(?:\d{2,}:)?\d{2}:\d{2}\.\d{3})>',re.I)
DIRECTION=re.compile(r'\[([^\]\n]{1,160})\]|\(([^()\n]{1,160})\)')
SOUNDS=re.compile(r'(?i)\b(?:music|applause|laughter|laughs|sighs|sobbing|door slams|музыка|смех|аплодисменты|вздох|шум)\b')


def annotated(raw,*,speaker='',style='',cue_id='',vtt=False,clock=None):
    """Return readable dialogue and sparse metadata. A turn without a timestamp has no time field."""
    meta={};spans=[];notes=[];state={}
    if cue_id:meta['cue_id']=cue_id
    if style:meta['style']=style
    if speaker:state.update(speaker=speaker,label_source='actor')
    emphasis=[k for tag,k in [('i','italic'),('b','bold'),('u','underline')]
              if re.search(r'<'+tag+r'(?:\s|>)|\{[^}]*\\'+tag+r'1',raw,re.I)]
    if emphasis:meta['emphasis']=emphasis
    def emit(segment):
        clean=html.unescape(re.sub(r'<[^>]*>|\{\\[^}]*\}','',segment)).strip()
        if not clean:return
        for line in clean.splitlines():
            line=line.strip()
            if not line:continue
            part=state.copy()
            prefix=PREFIX.fullmatch(line)
            if prefix and 'speaker' not in part:
                label=(prefix[1] or prefix[2]).strip()
                if label and (prefix[1] or label.isupper() or label.istitle()) and len(label.split())<=4:
                    part.update(speaker=label,label_source='prefix');line=prefix[3]
            # Keep parenthetical dialogue intact when its function is ambiguous.
            local=[]
            def note(match):
                value=match[1] or match[2]
                if match[2] and not (match.start()==0 or SOUNDS.search(value)):return match[0]
                local.append(value.strip());return ''
            spoken=DIRECTION.sub(note,line).strip()
            if local:
                notes.extend(local)
                if spoken:part['directions']=local
            if '♪' in line or '♫' in line:meta['music_marker']=True
            if spoken:spans.append(dict(part,text=spoken))
    pos=0
    if vtt:
        for m in CUE_TAG.finditer(raw):
            emit(raw[pos:m.start()]);pos=m.end()
            if m['time']:
                state['start_s']=clock(m['time'])
            elif m['end']:
                if m['end'].lower()=='v':
                    state.pop('speaker',None);state.pop('label_source',None);state.pop('voice_class',None)
                else:state.pop('language',None)
            else:
                tag,*classes=m['tag'].split('.')
                name=html.unescape(m['name']).strip()
                if tag.lower()=='v':
                    if name:state.update(speaker=name,label_source='vtt_voice')
                    if classes:state['voice_class']=classes
                elif name:state['language']=name
    emit(raw[pos:])
    if notes:meta['directions']=notes
    if not spans:
        text=html.unescape(re.sub(r'<[^>]*>|\{\\[^}]*\}','',raw)).strip()
        if notes:meta['kind']='sound' if any(SOUNDS.search(n) for n in notes) else 'annotation'
        if state.get('speaker'):meta.update(speaker=state['speaker'],label_source=state['label_source'])
        return text,meta or None
    for key in ('speaker','label_source','language','voice_class'):
        if spans[0].get(key) and all(p.get(key)==spans[0][key] for p in spans):meta[key]=spans[0][key]
    if any('start_s' in p for p in spans) or (len(spans)>1 and any(p.get('speaker') or p.get('language') for p in spans)):
        meta['parts']=spans
    return '\n'.join(p['text'] for p in spans),meta or None


def ass_events(text):
    active=False;columns=[]
    for line in text.splitlines():
        line=line.strip()
        if line.startswith('['):
            active=line.casefold()=='[events]';columns=[];continue
        if not active:continue
        kind,_,value=line.partition(':')
        if kind.casefold()=='format':
            columns=[name.strip().casefold() for name in value.split(',')]
        if kind.casefold()!='dialogue':continue
        if not {'start','end','text'}<=set(columns) or columns[-1]!='text' or len(set(columns))!=len(columns):
            raise ValueError('Неверное описание полей ASS/SSA.')
        parts=value.split(',',len(columns)-1)
        if len(parts)!=len(columns):raise ValueError('Не все поля события ASS/SSA заполнены.')
        fields=dict(zip(columns,(p.strip() for p in parts)))
        def timestamp(stamp):
            match=re.fullmatch(r'(\d{1,2}):([0-5]\d):([0-5]\d)\.(\d{2,3})',stamp)
            if not match:raise ValueError('Неверное время события ASS/SSA.')
            h,m,s,frac=match.groups()
            return (int(h)*3600000+int(m)*60000+int(s)*1000+int(frac.ljust(3,'0')))/1000
        raw=fields['text']
        if re.search(r'\{[^}]*\\p[1-9]',raw):continue
        raw=re.sub(r'\\[Nn]','\n',raw).replace(r'\h',' ')
        yield timestamp(fields['start']),timestamp(fields['end']),raw,dict(
            speaker=fields.get('name') or fields.get('actor',''),style=fields.get('style',''))
