"""Authenticated engine API for catalog acquisition and prepared text."""
from engine.shared.errors import SubtitleError

def handle(service,method,parts,query,body):
    from engine.shared.errors import APIError
    if query:raise APIError('Неизвестные параметры субтитров.')
    try:
        if parts==['catalogs'] and method=='GET':
            from engine.context.subtitles.multilingual import search_profiles
            return 200,dict(items=service.catalogs.providers(),language_profiles=search_profiles())
        if parts==['nearby'] and method=='POST':return 200,service.nearby(body)
        if parts==['search'] and method=='POST':return 200,service.catalogs.search(body)
        if parts==['prepare'] and method=='POST':return 201,service.prepare(body)
        raise APIError('Операция с субтитрами недоступна.',404,'unsupported_operation')
    except SubtitleError:raise
    except APIError:raise
    except ValueError as error:raise APIError(str(error),422,'invalid_subtitle') from None
