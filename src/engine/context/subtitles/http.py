"""Bounded HTTPS catalog reads, without redirects or credential forwarding."""
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler,ProxyHandler
from engine.context.subtitles.text import MAX_BYTES

from engine.shared.errors import SubtitleError

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*_args,**_kwargs):return None

def safe_url(url, provider=None):
    try:
        if not isinstance(url,str) or not url or len(url)>4096 or any(c.isspace() or ord(c)<32 or c=='\\' for c in url):
            raise ValueError()
        value=urlsplit(url);host=value.hostname or ''
        if host=='api.gestdown.info':owner='gestdown'
        elif host=='opensubtitles.com' or host.endswith('.opensubtitles.com'):owner='opensubtitles'
        else:raise ValueError()
        if (value.scheme!='https' or value.username is not None or value.password is not None or
                value.port not in (None,443) or value.fragment or provider not in (None,owner)):raise ValueError()
    except (TypeError,ValueError):raise SubtitleError('Каталог вернул недопустимый адрес загрузки.',502,'catalog_invalid_response') from None
    return url

def request(url,*,body=None,headers=None,timeout=15):
    import json
    safe_url(url);values={'User-Agent':'KadrLab/0.10','Accept':'application/json'};values.update(headers or {})
    if body is not None:values['Content-Type']='application/json'
    req=Request(url,data=None if body is None else json.dumps(body).encode(),headers=values)
    try:
        with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=timeout) as response:
            raw=response.read(MAX_BYTES+1)
            if len(raw)>MAX_BYTES:raise SubtitleError('Ответ каталога превышает 4 МиБ.',502,'catalog_invalid_response')
            return raw
    except HTTPError as error:
        code=error.code;error.close()
        mapping={404:('Ничего не найдено в каталоге.','catalog_not_found'),
            423:('Каталог обновляет сведения. Повторите поиск позже.','catalog_busy'),
            429:('Достигнут лимит каталога. Повторите позже.','catalog_rate_limit'),
            401:('Каталог требует действующий ключ доступа.','catalog_authorization'),
            403:('Каталог отклонил ключ или право загрузки.','catalog_authorization')}
        message,reason=mapping.get(code,('Каталог субтитров недоступен.','catalog_unavailable'))
        raise SubtitleError(message,code if code in mapping else 503,reason) from None
    except OSError:raise SubtitleError('Не удалось связаться с каталогом субтитров.',503,'catalog_unavailable') from None
