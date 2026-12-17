"""Group ASR words into source utterances."""
import re
from difflib import SequenceMatcher

def group_words(segments,turns,start,end,cues=(),*,join_orphans=False):
    """Subtitle boundaries split turns; ASR refines timing and audio decides identity."""
    rows=[]
    for segment in segments:
        first=len(rows)
        if segment.no_speech_prob>.65 and segment.avg_logprob<-.5: continue
        for word in segment.words or []:
            if (word.start+word.end)/2<start or not word.word.strip(): continue
            speakers={t['speaker']:0. for t in turns}
            for turn in turns:
                speakers[turn['speaker']]+=max(0,min(word.end,turn['end'])-max(word.start,turn['start']))
            speaker=max(speakers,key=speakers.get) if speakers and max(speakers.values())>.05 else -1
            a,b=max(start,word.start),word.end
            if b<=a: continue
            matches=[i for i,cue in enumerate(cues) if min(b,cue['end'])-max(a,cue['start'])>=(b-a)*.5]
            cue_index=matches[0] if len(matches)==1 else None
            previous=rows[-1] if rows else None
            same_cue=previous is not None and previous.get('subtitle_index')==cue_index
            terminal=re.search(r'([.!?。！？])["”’»)]*\s*$',previous['text'])if previous else None
            sentence_end=terminal and (terminal[1]!='.'or a-previous['end']>=.12)
            # A brief unassigned word is not a new character; a completed reply is a new phrase.
            compatible=previous is not None and (previous['speaker']==speaker or
                (cue_index is not None and -1 in (previous['speaker'],speaker)))
            if (join_orphans and previous and len(rows)>first and previous['speaker']==-1 and speaker!=-1
                    and 0<=a-previous['end']<=.04 and not terminal and same_cue
                    and (previous['end']-previous['start']<=.08 or word.word.lstrip().startswith(("'",'’')))
                    and not any(t['speaker']!=speaker and t['start']<previous['end'] and t['end']>previous['start'] for t in turns)):
                compatible=True
            if (same_cue and compatible and not sentence_end
                    and a-previous['end']<(2 if cue_index is not None else .65) and b-previous['start']<=7):
                rows[-1]['text']+=word.word
                rows[-1]['end']=b
                if rows[-1]['speaker']==-1:rows[-1]['speaker']=speaker
                rows[-1]['asr']['avg_logprob']=min(rows[-1]['asr']['avg_logprob'],round(segment.avg_logprob,3))
                rows[-1]['asr']['no_speech_prob']=max(rows[-1]['asr']['no_speech_prob'],round(segment.no_speech_prob,3))
                rows[-1]['asr']['subtitle_retry']|=getattr(segment,'subtitle_retry',False)
            else:
                row=dict(start=a,end=b,text=word.word,speaker=speaker,
                         asr=dict(avg_logprob=round(segment.avg_logprob,3),no_speech_prob=round(segment.no_speech_prob,3),
                                  subtitle_retry=getattr(segment,'subtitle_retry',False)))
                if cue_index is not None:
                    row.update(subtitle_index=cue_index,subtitle_hint=cues[cue_index]['text'],subtitle_kind=cues[cue_index].get('kind','unknown'))
                rows.append(row)
    rows=[row for row in rows if any(c.isalnum() for c in row['text'])]
    for row in rows:row['text']=row['text'].strip()
    for cue_index in {r['subtitle_index'] for r in rows if 'subtitle_index' in r}:
        shared=[r for r in rows if r.get('subtitle_index')==cue_index]
        cue=cues[cue_index]
        if len(shared)<2 and cue['start']>=start and cue['end']<=end:continue
        parts=[re.findall(r'\w+',row['text'].casefold()) for row in shared]
        heard=[word for part in parts for word in part]
        tokens=list(re.finditer(r'\w+',cue['text']))
        matcher=SequenceMatcher(None,heard,[m[0].casefold()for m in tokens],autojunk=False)
        aligned={}
        for tag,a,b,c,d in matcher.get_opcodes():
            if tag=='equal' or (tag=='replace' and b-a==d-c):
                aligned.update((i,c+i-a)for i in range(a,b))
        offset=0
        for row,part in zip(shared,parts):
            anchors=[aligned[i]for i in range(offset,offset+len(part))if i in aligned]
            offset+=len(part)
            row['subtitle_fragment']=True
            if matcher.ratio()<.5 or not anchors:
                row.pop('subtitle_hint',None)
                continue
            left,right=min(anchors),max(anchors)+1
            # Each fragment owns only its aligned words, including punctuation after the last word.
            row['subtitle_hint']=cue['text'][tokens[left].start():tokens[right].start()if right<len(tokens)else len(cue['text'])].strip(' -–—')
    rows=[row for row in rows if row['start']<end]
    for index,row in enumerate(rows):row['id']=index
    return rows
