"""Bounded subtitle search and utterance-local clues. Nothing here identifies a voice."""
import re
from engine.context.subtitles.context import language


def search_languages(original):
    """One request, at most four languages supported by the episode catalog."""
    from engine.context.subtitles.catalogs import NAMES
    original=language(original)
    slots=[original] if original in NAMES else []
    # English can surface omitted participants. Polish often marks 1st/2nd person gender.
    # Prefer a separate address-form clue when English is already the original.
    if original in ('ko','ja','zh','und'):extra=['en','pl','es']
    elif original in ('fr','es','de','it','pt'):extra=['pl','en','es']
    else:extra=['pl','es','en']
    return list(dict.fromkeys([*slots,'ru',*extra]))[:4]


def search_profiles():
    from engine.context.subtitles.catalogs import NAMES
    return {k:search_languages(k) for k in ['und',*sorted(NAMES)]}


def aligned(target,source):
    if target.get('overlap') or source.get('kind') in ('sound','music','annotation'):return False
    metadata=source.get('annotations') or {}
    if metadata.get('parts') and not metadata.get('speaker') and any(p.get('speaker') for p in metadata['parts']):return False
    text=source['text'].strip()
    if not text or re.search(r'[\[\]♪♫«»“”"]|(?:^|\s)[–—-]\s',text):return False
    if '\n' in text and not metadata.get('speaker'):return False
    if text.startswith('(') and text.endswith(')'):return False
    overlap=min(target['end_s'],source['end_s'])-max(target['start_s'],source['start_s'])
    return overlap>0 and overlap>=.6*max(target['end_s']-target['start_s'],source['end_s']-source['start_s'])


# Conservative surface signals. Missing forms stay unknown. They are never scene facts.
_PATTERNS={
    'pl': [('speaker_gender','female',r'\b\w+łam\b'),('speaker_gender','male',r'\b\w+łem\b'),
           ('addressee_gender','female',r'\b\w+łaś\b'),('addressee_gender','male',r'\b\w+łeś\b')],
    'ru': [('speaker_gender','female',r'\bя\s+(?:не\s+)?[а-яё]+ла\b'),
           ('speaker_gender','male',r'\bя\s+(?:не\s+)?(?:[а-яё]+л|[а-яё]*шёл)\b'),
           ('address_form','informal',r'\bты\b')],
    'es': [('address_form','formal',r'\busted\b'),('address_form','informal',r'\btú\b'),
           ('addressee_number','plural',r'\b(?:ustedes|vosotr[oa]s)\b')],
    'fr': [('address_form','informal',r'\btu\b')],
    'de': [('address_form','informal',r'\bdu\b'),('addressee_number','plural',r'\bihr seid\b')],
    'it': [('address_form','informal',r'\btu\b')],
    'en': [('addressee_number','plural',r'\byou (?:both|all|two)\b')]
}


def signals(cue):
    for key,value,pattern in _PATTERNS.get(language(cue.get('language') or 'und'),()):
        match=re.search(pattern,cue['text'],re.I)
        if match:yield key,value,match.group()


def rank(cue,target,original):
    code=language(cue.get('language') or 'und')
    clues=list(signals(cue))
    explicit=bool(clues or (code=='en' and re.search(r'\b(?:he|she|they|we|you|him|her)\b',cue['text'],re.I)))
    labelled=bool((cue.get('annotations') or {}).get('speaker'))
    return (not (explicit or labelled),-len(clues),not labelled,code!=language(original),
            abs(cue['start_s']-target['start_s'])+abs(cue['end_s']-target['end_s']))


def diverse(cues,target,original):
    """One aligned translation per language before spending bytes on adjacent original dialogue."""
    first=[];nearby=[];languages=set();seen=set()
    for cue in sorted(cues,key=lambda c:rank(c,target,original)):
        code=language(cue['language'])
        text=' '.join(cue['text'].casefold().split())
        if aligned(target,cue) and code not in languages:
            first.append(cue);languages.add(code);seen.add((code,text))
    for cue in cues:
        code=language(cue['language'])
        if code!=language(original):continue
        key=(code,' '.join(cue['text'].casefold().split()))
        if key in seen:continue
        if code in languages and aligned(target,cue):continue
        seen.add(key);nearby.append(cue)
    first.sort(key=lambda c:language(c['language'])!=language(original))
    # Preserve multi-voice and non-speech annotations as context, never as speaker evidence.
    extras=[c for c in cues if c.get('annotations') and c['start_s']<target['end_s'] and c['end_s']>target['start_s']
            and c not in first and c not in nearby and not aligned(target,c)]
    return first[:4]+extras[:2]+nearby


def role_clues(data):
    """Keep only unopposed cues in the current permitted, size-limited input."""
    grouped={}
    for cue in data['subtitles']:
        if not aligned(data['target'],cue):continue
        for key,value,quote in signals(cue):
            values=grouped.setdefault(key,{})
            values.setdefault(value,dict(value=value,evidence=[dict(source_id=cue['source_id'],quote=quote)]))
    for key,hint in data.get('facts',{}).get('subtitle_roles',{}).items():
        if hint.get('evidence'):grouped.setdefault(key,{})[hint['value']]=hint
    return {key:next(iter(values.values())) for key,values in grouped.items() if len(values)==1}


def subtitle_source(cue,original):
    code=language(cue.get('language') or 'und')
    return dict(cue,source_kind='subtitle',speaker_id=None,
                translated_hint=code not in (language(original),'und','unknown'))


def supplied_languages(cues):
    return sorted({c['language'] for c in cues if c.get('language') and c.get('source_id','').startswith('sub-')})
