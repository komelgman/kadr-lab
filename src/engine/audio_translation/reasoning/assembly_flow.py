"""Feed independently observed fragments to the generation-local assembler."""
import copy
import math
from engine.audio_translation.participants.memory import allowed
from engine.audio_translation.reasoning.assembly import UtteranceAssembler
from engine.shared.instrumentation import observe


class AssemblyFlow:
    def __init__(self,*,generation):
        self.generation=generation
        self.assembler=UtteranceAssembler(generation=generation)
        self.seen={};self.delivered=set()

    def pending(self):return self.assembler.pending()

    def _current(self,job):return job.get('view',{}).get('generation')==self.generation

    @staticmethod
    def _row(value):
        if not isinstance(value,dict):raise ValueError('Invalid observation.')
        row=dict(id=value.get('source_id'),text=value.get('text'),start_s=value.get('start_s'),
            end_s=value.get('end_s'),speaker_id=value.get('speaker_id'),overlap=value.get('overlap',False))
        return UtteranceAssembler._fragment(row)

    @staticmethod
    def _cue(value):
        result=copy.deepcopy(value)
        if 'id' not in result:result['id']=result.get('source_id')
        return result

    @staticmethod
    def _budget(row,now,deadline_for,reserve_for):
        deadline=deadline_for(row['start_s']);reserve=reserve_for(copy.deepcopy(row))
        if reserve is None:deadline=now;reserve=0.
        UtteranceAssembler._budget(now,deadline,reserve)
        return deadline,reserve

    def _record(self,rows):
        for row in rows:self.delivered.update(row['source_ids'])
        return rows

    def _tick(self,now,deadline_for,reserve_for,text_scope):
        pending=self.assembler.pending()
        budgets=[(row['utterance_id'],self._budget(row,now,deadline_for,reserve_for)) for row in pending]
        for ident,(deadline,reserve) in budgets:self.assembler.retime(ident,deadline=deadline,reserve=reserve)
        return self._record(self.assembler.expire(now=now,text_scope=text_scope))

    def tick(self,job,*,now,deadline_for,reserve_for,text_scope):
        if not self._current(job):return []
        with observe(job,'tool.utterance_assembly_tick','recognition') as operation:
            result=self._tick(now,deadline_for,reserve_for,text_scope)
            operation.result=dict(released=len(result),pending=len(self.pending()))
            return result

    def feed(self,job,observations,*,now,deadline_for,reserve_for,audio_scope,text_scope,subtitles=(),enabled=True):
        if not self._current(job):return []
        if type(enabled) is not bool:raise ValueError('Invalid assembly option.')
        if not isinstance(audio_scope,(list,tuple)) or len(audio_scope)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in audio_scope) or audio_scope[0]>audio_scope[1]:
            raise ValueError('Invalid audio capability.')
        UtteranceAssembler._scope(text_scope)
        rows=sorted((self._row(value) for value in observations),key=lambda row:(row['start_s'],row['end_s'],row['id']))
        if any(not allowed(row,audio_scope) for row in rows):raise ValueError('Observation exceeds audio capability.')
        batch={}
        for row in rows:
            previous=batch.get(row['id'],self.seen.get(row['id']))
            if previous is not None and previous!=row:raise ValueError('Observation ID changed.')
            batch[row['id']]=row
        cues=[self._cue(cue) for cue in subtitles]
        for row in rows:UtteranceAssembler._subtitles(cues,text_scope,row)
        budgets={row['id']:self._budget(row,now,deadline_for,reserve_for) for row in rows} if enabled else {}
        with observe(job,'tool.utterance_assembly','recognition',[r['id'] for r in rows],
                     input=dict(observations=observations,subtitles=subtitles),parameters=dict(enabled=enabled)) as operation:
            if not enabled:
                released=self._record(self.assembler.drain_disabled())
                for row in rows:
                    self.seen[row['id']]=copy.deepcopy(row)
                    if row['id'] in self.delivered:continue
                    result=dict(utterance_id=row['id'],generation=self.generation,status='ready',reason='disabled',
                        text=row['text'],start_s=row['start_s'],end_s=row['end_s'],speaker_id=row['speaker_id'],
                        source_ids=[row['id']],fragments=[row],subtitle_context=[],
                        uncertain=row['speaker_id'] is None or row['overlap'])
                    released.extend(self._record([result]))
            else:
                released=self._tick(now,deadline_for,reserve_for,text_scope)
                for row in rows:
                    self.seen[row['id']]=copy.deepcopy(row)
                    if row['id'] in self.delivered:continue
                    deadline,reserve=budgets[row['id']]
                    released.extend(self._record(self.assembler.offer(row,generation=self.generation,now=now,
                        deadline=deadline,reserve=reserve,subtitles=cues,text_scope=text_scope)))
            operation.result=dict(observed=len(rows),released=len(released),pending=len(self.pending()),enabled=enabled)
            return released

    def finish(self,job,*,now,text_scope):
        if not self._current(job):return []
        with observe(job,'tool.utterance_assembly_end','recognition') as operation:
            expired=self._record(self.assembler.expire(now=now,text_scope=text_scope))
            result=expired+self._record(self.assembler.finish())
            operation.result=dict(released=len(result))
            return result

    def cancel(self):self.assembler.cancel();self.seen.clear();self.delivered.clear()
