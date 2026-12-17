"""Evidence precedes each independently validated participant value."""
import copy,hashlib,json
from typing import Literal
from pydantic import Field
from engine.contracts import Contract

class Evidence(Contract):
    source_id: str=Field(min_length=1,max_length=160)
    quote: str=Field(min_length=1,max_length=160)

class IdentityDecision(Contract):
    evidence: list[Evidence]=Field(max_length=4)
    value: str|None=Field(min_length=1,max_length=128)

class GenderDecision(Contract):
    evidence: list[Evidence]=Field(max_length=4)
    value: Literal['female','male','unknown','not_applicable']

class ParticipantLine(Contract):
    id: int=Field(ge=0)
    speaker: IdentityDecision
    speaker_gender: GenderDecision
    addressee: IdentityDecision
    addressee_gender: GenderDecision
    question: str|None=Field(min_length=1,max_length=240)

class ParticipantBatch(Contract):
    lines: list[ParticipantLine]=Field(min_length=1,max_length=3)

SCHEMA_HASH=hashlib.sha256(json.dumps(ParticipantBatch.model_json_schema(),sort_keys=True).encode()).hexdigest()

def archive_decision(value,save_text):
    """Anonymous values/references survive; source quotations obey text recording."""
    result={k:copy.deepcopy(value[k]) for k in ('status','schema_sha256','reason_code') if k in value}
    result['fields']={}
    for name in ('speaker','speaker_gender','addressee','addressee_gender'):
        item=value.get('fields',{}).get(name)
        if not isinstance(item,dict):continue
        result['fields'][name]=dict(value=copy.deepcopy(item.get('value')),evidence=[
            {k:proof[k] for k in (('source_id','quote') if save_text else ('source_id',)) if k in proof}
            for proof in item.get('evidence',[]) if isinstance(proof,dict)])
    if save_text and 'question' in value:result['question']=value['question']
    return result
