"""Accumulate observed speech fragments without blocking other speakers."""
import copy
import math
import re
import threading


def _finite(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value)


def _terminal(text):
    value=text.rstrip().rstrip('"\'”’»)]}').rstrip()
    return bool(value) and not value.endswith(('...','…')) and value[-1] in '.!?。！？'


def _words(text):
    return re.findall(r'\w+',text.casefold())


def _join(left,right):
    left=left.rstrip()
    if left.endswith('...'):left=left[:-3].rstrip()
    elif left.endswith('…'):left=left[:-1].rstrip()
    return left+' '+right.lstrip()


class UtteranceAssembler:
    """One generation of open utterances; the scheduler supplies wall-clock budgets."""
    def __init__(self,*,generation):
        if type(generation) is not int or generation<1:raise ValueError('Invalid generation.')
        self.generation=generation
        self._lock=threading.RLock()
        self._open=[]
        self._seen={}
        self._closed=False

    def pending(self):
        with self._lock:return copy.deepcopy(self._open)

    @staticmethod
    def _budget(now,deadline,reserve):
        if not all(_finite(v) for v in (now,deadline,reserve)) or reserve<0:
            raise ValueError('Invalid assembly budget.')

    @staticmethod
    def _fragment(value):
        if not isinstance(value,dict):raise ValueError('Invalid speech fragment.')
        row=copy.deepcopy(value)
        if not isinstance(row.get('id'),str) or not row['id'] or not isinstance(row.get('text'),str) or not row['text'].strip():
            raise ValueError('Speech fragment needs an ID and text.')
        if not _finite(row.get('start_s')) or not _finite(row.get('end_s')) or row['start_s']<0 or row['end_s']<=row['start_s']:
            raise ValueError('Invalid speech interval.')
        if row.get('speaker_id') is not None and (not isinstance(row['speaker_id'],str) or not row['speaker_id']):
            raise ValueError('Invalid speaker ID.')
        if type(row.get('overlap',False)) is not bool:raise ValueError('Invalid overlap flag.')
        row['text']=row['text'].strip();row.setdefault('speaker_id',None);row.setdefault('overlap',False)
        return row

    @staticmethod
    def _scope(text_scope):
        if not isinstance(text_scope,(tuple,list)) or len(text_scope)!=2 or not all(_finite(v) for v in text_scope) or text_scope[1]<text_scope[0]:
            raise ValueError('Invalid permitted subtitle interval.')

    @classmethod
    def _subtitles(cls,subtitles,text_scope,fragment):
        cls._scope(text_scope)
        result=[]
        for cue in subtitles:
            if not isinstance(cue,dict) or not isinstance(cue.get('id'),str) or not isinstance(cue.get('text'),str):
                raise ValueError('Invalid subtitle cue.')
            start,end=cue.get('start_s'),cue.get('end_s')
            if not _finite(start) or not _finite(end) or end<=start:raise ValueError('Invalid subtitle interval.')
            if start<text_scope[0] or end>text_scope[1]:continue
            if start>=fragment['end_s'] or end<=fragment['start_s']:continue
            result.append(copy.deepcopy(cue))
        return result

    @staticmethod
    def _complete(row):
        if _terminal(row['text']):return 'punctuation'
        if row['text'].rstrip().endswith(('...','…')):return None
        spoken=_words(row['text'])
        if not spoken:return None
        for cue in row['subtitle_context']:
            if cue.get('kind','unknown') in ('speech','lyrics','unknown') and _terminal(cue['text']) and _words(cue['text'])==spoken:
                return 'subtitle_boundary'
        return None

    def _release(self,row,*,status,reason,uncertain=False):
        self._open.remove(row)
        result=copy.deepcopy(row)
        result.update(status=status,reason=reason,uncertain=bool(row['uncertain'] or uncertain))
        return result

    def expire(self,*,now,text_scope=None):
        if not _finite(now):raise ValueError('Invalid clock.')
        if text_scope is not None:self._scope(text_scope)
        with self._lock:
            if text_scope is not None:
                for row in self._open:
                    row['subtitle_context']=[cue for cue in row['subtitle_context']
                        if text_scope[0]<=cue['start_s'] and cue['end_s']<=text_scope[1]]
            return [self._release(row,status='partial',reason='deadline',uncertain=True)
                    for row in list(self._open) if now+row['reserve_s']>=row['deadline_s']]

    def retime(self,utterance_id,*,deadline,reserve):
        self._budget(0.,deadline,reserve)
        with self._lock:
            row=next((r for r in self._open if r['utterance_id']==utterance_id),None)
            if row is None:return False
            row['deadline_s']=deadline;row['reserve_s']=reserve
            return True

    def offer(self,fragment,*,generation,now,deadline,reserve,subtitles=(),text_scope,continuation_id=None):
        with self._lock:
            if generation!=self.generation:return []
            if self._closed:raise ValueError('Assembly is already closed.')
            self._budget(now,deadline,reserve)
            fragment=self._fragment(fragment)
            cues=self._subtitles(subtitles,text_scope,fragment)
            seen=self._seen.get(fragment['id'])
            if seen is not None:
                if seen!=fragment:raise ValueError('Fragment ID was reused with different content.')
                return self.expire(now=now,text_scope=text_scope)
            self._seen[fragment['id']]=copy.deepcopy(fragment)
            released=self.expire(now=now,text_scope=text_scope)
            if released and continuation_id is not None:return released
            speaker=fragment['speaker_id']
            if speaker is not None and not fragment['overlap']:
                for row in list(self._open):
                    if row['speaker_id'] is not None and row['speaker_id']!=speaker and fragment['start_s']>=row['end_s']:
                        released.append(self._release(row,status='ready',reason='speaker_change',uncertain=True))
            row=next((r for r in self._open if speaker is not None and r['speaker_id']==speaker and
                      not fragment['overlap'] and fragment['start_s']>=r['end_s']),None)
            if continuation_id is not None and not released:
                row=next(r for r in self._open if r['utterance_id']==continuation_id)
                if (fragment['overlap'] or fragment['start_s']<row['end_s'] or
                        (speaker and row['speaker_id'] and speaker!=row['speaker_id'])):
                    raise ValueError('Incompatible continuation.')
                row['speaker_id']=row['speaker_id'] or speaker
            if row is None:
                row=dict(utterance_id=fragment['id'],generation=generation,status='waiting',reason='continuation',
                    text=fragment['text'],start_s=fragment['start_s'],end_s=fragment['end_s'],speaker_id=speaker,
                    source_ids=[fragment['id']],fragments=[fragment],subtitle_context=cues,
                    deadline_s=deadline,reserve_s=reserve,uncertain=speaker is None or fragment['overlap'])
                self._open.append(row)
            else:
                row['text']=_join(row['text'],fragment['text']);row['end_s']=fragment['end_s']
                row['source_ids'].append(fragment['id']);row['fragments'].append(fragment)
                row['deadline_s']=min(row['deadline_s'],deadline);row['reserve_s']=max(row['reserve_s'],reserve)
                ids={cue['id'] for cue in row['subtitle_context']}
                row['subtitle_context'].extend(c for c in cues if c['id'] not in ids)
            reason=self._complete(row)
            if reason:released.append(self._release(row,status='ready',reason=reason))
            else:released.extend(self.expire(now=now))
            return released

    def finish(self):
        with self._lock:
            self._closed=True
            return [self._release(row,status='partial',reason='source_end',uncertain=True) for row in list(self._open)]

    def drain_disabled(self):
        with self._lock:
            return [self._release(row,status='partial',reason='disabled',uncertain=True) for row in list(self._open)]

    def cancel(self):
        with self._lock:
            self._closed=True;self._open.clear();self._seen.clear()
