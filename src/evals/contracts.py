"""Inputs, reference assertions and transport fixtures have separate owners."""
import hashlib,json
from evals import canonical_context
from typing import Any,Literal
from pydantic import BaseModel,ConfigDict,Field,model_validator


class Contract(BaseModel):
    model_config=ConfigDict(strict=True,extra='forbid',frozen=True,hide_input_in_errors=True)


class Assertion(Contract):
    name: str=Field(min_length=1)
    path: list[str|int]=Field(min_length=1)
    operator: Literal['equals','one_of','text','present','evidence']='equals'
    value: Any
    wrong: list[Any]=Field(default_factory=list)
    metric: Literal['behavior','field','text']='behavior'

    @model_validator(mode='after')
    def payload(self):
        if self.operator in ('one_of','text') and (not isinstance(self.value,list) or not self.value):
            raise ValueError('Alternatives must be nonempty.')
        if self.operator=='text' and any(not isinstance(v,str) or not v.strip() for v in self.value+self.wrong):
            raise ValueError('Text alternatives must be nonempty strings.')
        if self.operator=='present' and type(self.value) is not bool:raise ValueError('Presence needs a boolean.')
        if self.operator=='evidence' and (not isinstance(self.value,dict) or not self.value.get('source_ids') or not self.value.get('cues')):
            raise ValueError('Evidence needs permitted source IDs and explicit cues.')
        return self


class Case(Contract):
    id: str=Field(pattern=r'^[a-z0-9][a-z0-9_.-]*$')
    revision: int=Field(default=1,ge=1)
    suite: str=Field(min_length=1)
    tags: list[str]=Field(default_factory=list)
    origin: str=Field(min_length=1)
    rationale: str=Field(min_length=1)
    input: dict
    conditions: dict=Field(default_factory=dict)
    expected: list[Assertion]=Field(default_factory=list)
    reference_status: Literal['verified','disputed']='verified'
    issue_id: str|None=None
    reference_context: dict=Field(default_factory=dict)
    target: Literal['model','mechanics']='model'
    scripted_responses: list[dict]=Field(default_factory=list)

    @model_validator(mode='after')
    def reference(self):
        if self.reference_status=='verified' and not self.expected:raise ValueError('Verified cases require assertions.')
        if len({a.name for a in self.expected})!=len(self.expected):raise ValueError('Assertion names must be unique.')
        return self


def digest(value):
    data=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def fingerprints(case):
    return dict(input_sha256=digest(dict(input=case.input,conditions=case.conditions)),
                reference_sha256=reference_digest([c.model_dump() for c in case.expected],case.reference_status,case.rationale,case.reference_context))


def reference_digest(expected,status,rationale,context=None):
    value=dict(expected=expected,status=status,rationale=rationale)
    context=canonical_context(context)
    if context:value['context']=context
    return digest(value)
