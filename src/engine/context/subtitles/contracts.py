"""Feature-owned public inputs; text permissions are independent of audio access."""
from typing import Annotated,Literal
from engine.shared.catalog_policy import CatalogId
from pydantic import BaseModel,ConfigDict,Field,model_validator

class Command(BaseModel):
    model_config=ConfigDict(strict=True,extra='forbid',hide_input_in_errors=True)

Language=Annotated[str,Field(pattern=r'^[a-z]{2,3}(?:-[A-Z]{2})?$',max_length=6)]
Identifier=Annotated[str,Field(pattern=r'^[a-f0-9]{32}$')]

class SubtitleOptions(Command):
    mode: Literal['none','original','original_target','all']='none'
    access: Literal['none','window','full']='none'
    sources: list[Identifier]=Field(default_factory=list,max_length=32)
    @model_validator(mode='after')
    def consistent(self):
        if len(set(self.sources))!=len(self.sources):raise ValueError('Duplicate subtitle source.')
        if self.mode=='none':
            if self.sources or self.access!='none':raise ValueError('Disabled subtitles have no sources or text access.')
        elif not self.sources or self.access=='none':raise ValueError('Subtitle hints require prepared sources and text access.')
        return self

class LocalSource(Command):
    kind: Literal['file']
    path: str=Field(min_length=1,max_length=32768)

class EmbeddedSource(Command):
    kind: Literal['embedded']
    stream_index: int=Field(strict=True,ge=0,le=65535)

class CatalogSource(Command):
    kind: Literal['catalog']
    candidate_id: Identifier

class NearbySubtitles(Command):
    video_path: str=Field(min_length=1,max_length=32768)


class PrepareSubtitle(NearbySubtitles):
    source: Annotated[LocalSource|CatalogSource|EmbeddedSource,Field(discriminator='kind')]
    language: Language|None=None
    offset_s: Annotated[float,Field(strict=True,allow_inf_nan=False,ge=-86400,le=86400)]=0
    confirmed: bool
    @model_validator(mode='after')
    def require_confirmation(self):
        if self.confirmed is not True:raise ValueError('Confirmation required.')
        return self

class SearchSubtitles(Command):
    catalog: CatalogId
    title: str=Field(min_length=3,max_length=160)
    year: Annotated[int,Field(strict=True,ge=1888,le=2200)]|None=None
    season: Annotated[int,Field(strict=True,ge=0,le=1000)]|None=None
    episode: Annotated[int,Field(strict=True,ge=1,le=10000)]|None=None
    languages: list[Language]=Field(min_length=1,max_length=4)
    @model_validator(mode='after')
    def episode_pair(self):
        if (self.season is None)!=(self.episode is None):raise ValueError('Season and episode must be supplied together.')
        if len(set(self.languages))!=len(self.languages):raise ValueError('Duplicate language.')
        return self
