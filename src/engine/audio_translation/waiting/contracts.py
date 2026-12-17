"""Public lifecycle metadata; private candidates and model state stay in memory."""
from typing import Literal
from pydantic import Field,model_validator
from engine.contracts import Contract,Nonnegative

Outcome=Literal['resolved','neutral','assumed','unavailable']


class Continuation(Contract):
    task_id: str=Field(min_length=1,max_length=128)
    generation: int=Field(ge=1)
    version: int=Field(ge=1)
    status: Literal['waiting','resuming','final','cancelled']
    outcome: Outcome|None=None
    question: str|None=Field(default=None,max_length=240)
    observed_until_s: Nonnegative
    evidence_revision: int=Field(ge=0)
    elapsed_ms: int=Field(ge=0)
    remaining_ms: int=Field(ge=0)
    reason_code: Literal['source_pending','source_changed','source_failed','deadline','cancelled','resolved','neutral','assumed','unavailable']
    assumed_fields: list[Literal['speaker_gender','addressee_gender']]=Field(default_factory=list)

    @model_validator(mode='after')
    def terminal(self):
        if (self.status=='final')!=(self.outcome is not None):raise ValueError('Only a final continuation has an outcome.')
        if self.assumed_fields and self.outcome!='assumed':raise ValueError('An assumption needs an assumed outcome.')
        return self


def archive(value,save_text):
    safe={k:value[k] for k in Continuation.model_fields if k in value}
    if not save_text:safe.pop('question',None)
    return Continuation.model_validate(safe).model_dump(exclude_none=True)
