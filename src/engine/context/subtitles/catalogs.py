"""Two catalog adapters and short-lived, server-owned download candidates."""
import json,os,re,threading,time,uuid
from itertools import zip_longest
from urllib.parse import quote,urlencode
from engine.context.subtitles.contracts import SearchSubtitles
from engine.shared.catalog_policy import catalog_ids
from engine.context.subtitles.service import command
from engine.context.subtitles.context import language
from engine.context.subtitles.http import request as http_request,SubtitleError,safe_url

GESTDOWN='https://api.gestdown.info'
OPENSUBTITLES='https://api.opensubtitles.com/api/v1'
NAMES={'en':'English','ru':'Russian','fr':'French','de':'German','es':'Spanish','it':'Italian',
       'pt':'Portuguese','pt-BR':'Brazilian Portuguese','ja':'Japanese','ko':'Korean','pl':'Polish','zh':'Chinese','uk':'Ukrainian'}

def invalid_response():
    return SubtitleError('Неверный ответ каталога субтитров.',502,'catalog_invalid_response')


def records(value):
    if not isinstance(value,list) or any(not isinstance(row,dict) for row in value):
        raise invalid_response()
    return value


def label(value):
    if not isinstance(value,str) or len(value)>512 or any(ord(c)<32 for c in value):
        raise invalid_response()
    return value


def remote_id(value):
    if type(value) not in (str,int) or not re.fullmatch('[A-Za-z0-9_-]{1,100}',str(value)):
        raise invalid_response()
    return str(value)


class Catalogs:
    def __init__(self,request=None,api_key=None,*,allowed=()):
        self.allowed=tuple(catalog_ids(allowed))
        self.request=request or http_request;self.api_key=api_key;self.lock=threading.Lock();self.candidates={}
        self.network=request is None;self.next_request=0

    def providers(self):
        return [dict(id=name,name=title,allowed=name in self.allowed,
                     available=name in self.allowed and (name=='gestdown' or bool(self.key())),
                     episodes_only=name=='gestdown')
                for name,title in [('gestdown','Gestdown'),('opensubtitles','OpenSubtitles')]]

    def require(self,provider):
        if provider not in self.allowed:
            raise SubtitleError('Пользователь не разрешил обращение к каталогу.',403,'catalog_not_allowed')

    def key(self):return self.api_key if self.api_key is not None else os.environ.get('KADR_OPENSUBTITLES_API_KEY','')

    def call(self,provider,url,deadline,*,body=None,headers=None,json_response=True,not_found=False):
        self.require(provider)
        safe_url(url,provider)
        if time.monotonic()>=deadline:raise SubtitleError('Истёк срок запроса каталога.',504,'catalog_timeout')
        if self.network:
            # Serialize admission, not the network read; cap the local application at 2 requests/s.
            with self.lock:
                delay=max(0,self.next_request-time.monotonic())
                if delay:time.sleep(delay)
                self.next_request=time.monotonic()+.5
        try:raw=self.request(url,body=body,headers=headers or {},timeout=max(.1,min(15,deadline-time.monotonic())))
        except SubtitleError as error:
            if not_found and error.code=='catalog_not_found':return {}
            raise
        if not json_response:return raw
        try:
            def reject_constant(_):raise invalid_response()
            value=json.loads(raw,parse_constant=reject_constant)
            if not isinstance(value,dict):raise ValueError()
            return value
        except (ValueError,RecursionError):raise invalid_response() from None

    def search(self,payload):
        query=command(SearchSubtitles,payload);deadline=time.monotonic()+40
        self.require(query.catalog)
        if query.catalog=='gestdown':items=self.gestdown(query,deadline)
        else:items=self.opensubtitles(query,deadline)
        # Keep an abundant language from exhausting the candidate limit.
        groups={}
        for item in items:groups.setdefault(item['language'],[]).append(item)
        for group in groups.values():
            group.sort(key=lambda c:(not c.get('hearing_impaired'),c.get('format') not in ('ass','ssa','vtt')))
        items=[row for batch in zip_longest(*groups.values()) for row in batch if row]
        public=[]
        with self.lock:
            now=time.monotonic();self.candidates={k:v for k,v in self.candidates.items() if v['expires']>now}
            for candidate in items[:80]:
                identifier=uuid.uuid4().hex;candidate['expires']=now+900;self.candidates[identifier]=candidate
                public.append(dict(candidate_id=identifier,**{k:v for k,v in candidate.items() if k not in ('expires','remote_id')}))
            while len(self.candidates)>512:self.candidates.pop(next(iter(self.candidates)))
        return dict(status='found' if public else 'empty',items=public,requires_confirmation=True)

    def gestdown(self,query,deadline):
        if query.season is None:raise SubtitleError('Для Gestdown укажите сезон и серию.')
        if any(lang not in NAMES and language(lang) not in NAMES for lang in query.languages):raise SubtitleError('Этот язык не поддержан адаптером Gestdown.')
        shows=records(self.call('gestdown',GESTDOWN+'/shows/search/'+quote(query.title,safe=''),deadline,not_found=True).get('shows',[]))
        exact=[s for s in shows if label(s.get('name')).casefold()==query.title.casefold()]
        result=[]
        for show in (exact or shows)[:3]:
            show_id=remote_id(show.get('id'))
            for lang in query.languages:
                name=NAMES.get(lang,NAMES.get(language(lang)))
                value=self.call('gestdown',f'{GESTDOWN}/subtitles/get/{show_id}/{query.season}/{query.episode}/'+quote(name,safe=''),deadline,not_found=True)
                episode=value.get('episode',{})
                if not isinstance(episode,dict):raise invalid_response()
                if (episode.get('season'),episode.get('number'),episode.get('show'))!=(query.season,query.episode,show.get('name')):continue
                for item in records(value.get('matchingSubtitles',[])):
                    if item.get('completed') is not True:continue
                    identifier=remote_id(item.get('subtitleId'))
                    if identifier.startswith('sp_'):continue
                    result.append(dict(provider='gestdown',remote_id=identifier,language=language(lang),
                        hearing_impaired=item.get('hearingImpaired') is True or bool(re.search(r'\b(?:SDH|HI|CC)\b',str(item.get('version','')),re.I)),label=show['name'],release=label(item.get('version') or ''),season=query.season,episode=query.episode,year=None))
        return result

    def headers(self):
        key=self.key()
        if not key:raise SubtitleError('Настройте локальный ключ OpenSubtitles: KADR_OPENSUBTITLES_API_KEY.',503,'catalog_key_required')
        return {'Api-Key':key,'User-Agent':'KadrLab/0.10'}

    def opensubtitles(self,query,deadline):
        params=dict(query=query.title,languages=','.join(query.languages),machine_translated='exclude',ai_translated='exclude')
        if query.year is not None:params['year']=query.year
        if query.season is not None:params.update(season_number=query.season,episode_number=query.episode)
        value=self.call('opensubtitles',OPENSUBTITLES+'/subtitles?'+urlencode(params),deadline,headers=self.headers(),not_found=True)
        result=[]
        for row in records(value.get('data',[])):
            item=row.get('attributes',{})
            if not isinstance(item,dict):raise invalid_response()
            feature=item.get('feature_details',{});lang=item.get('language')
            if not isinstance(feature,dict) or type(feature.get('year')) not in (int,type(None)):raise invalid_response()
            if item.get('machine_translated') or item.get('ai_translated') or lang not in query.languages:continue
            if query.episode is not None and (feature.get('season_number'),feature.get('episode_number'))!=(query.season,query.episode):continue
            if query.episode is None and query.year is not None and feature.get('year') not in (None,query.year):continue
            for file in records(item.get('files',[])):
                if type(file.get('file_id')) is not int or file['file_id']<=0:continue
                suffix=str(file.get('file_name') or '').split('.')[-1].lower()
                result.append(dict(provider='opensubtitles',remote_id=file['file_id'],language=lang,
                    hearing_impaired=item.get('hearing_impaired') is True,
                    format=suffix if suffix in ('srt','vtt','ass','ssa') else None,
                    label=label(feature.get('parent_title') or feature.get('title') or query.title),release=label(item.get('release') or file.get('file_name') or ''),
                    season=query.season,episode=query.episode,year=feature.get('year')))
        return result

    def download(self,identifier):
        with self.lock:candidate=dict(self.candidates.get(identifier,{}))
        if not candidate or candidate['expires']<=time.monotonic():raise SubtitleError('Результат поиска устарел. Найдите субтитры заново.',409,'subtitle_candidate_expired')
        deadline=time.monotonic()+30
        self.require(candidate['provider'])
        if candidate['provider']=='gestdown':
            url=GESTDOWN+'/subtitles/download/'+candidate['remote_id'];suffix='.srt'
        else:
            body=dict(file_id=candidate['remote_id'])
            if not candidate.get('format'):body['sub_format']='srt'
            value=self.call('opensubtitles',OPENSUBTITLES+'/download',deadline,body=body,headers=self.headers())
            url=value.get('link')
            returned=str(value.get('file_name') or '').split('.')[-1].lower()
            suffix='.'+(returned if returned in ('ass','ssa','vtt','srt') else candidate.get('format') or 'srt')
        raw=self.call(candidate['provider'],url,deadline,json_response=False)
        metadata={k:candidate[k] for k in ('language','provider','label','release')}
        return raw,suffix,metadata
