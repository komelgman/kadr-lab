"""Evaluate completed, source-bound experiments from read-only snapshots."""
import copy
from lab.features.evaluation.dataset import GoldenRelease, number, packed, sha256, valid_hash
from lab.features.evaluation.metrics import PROTOCOL, score


def evaluate(experiment,session,root,clip_id,*,manifest_sha256=None):
    try:
        if not experiment.get('experiment_id') or experiment['execution']['session_id']!=session['session_id']:
            raise ValueError('Сеанс не принадлежит выбранному опыту.')
        if (session.get('stage')!='complete' or session.get('archive_status')=='interrupted' or
                session.get('history_status')=='partial' or session.get('history',{}).get('status') in ('partial','unavailable') or session.get('partial') or session.get('state')=='failed'):
            raise ValueError('Для оценки нужна полностью обработанная сцена без прерывания.')
        conditions=experiment['conditions'];source=conditions['source'];scene=conditions['range']
        start,end=scene['from_s'],scene['to_s']
        if not number(start) or not number(end) or start<0 or end<=start:
            raise ValueError('Некорректные границы сцены опыта.')
        expected=scene
        if conditions.get('contract_version')=='scene-experiment/2':
            import math
            from lab.features.experiments.feed import RATE
            expected=dict(from_s=math.ceil(start*RATE)/RATE,to_s=math.floor(end*RATE)/RATE)
        if session.get('range')!=expected:raise ValueError('Границы сеанса не совпали с опытом.')
        if not valid_hash(source.get('sha256')) or not valid_hash(experiment.get('conditions_sha256')):
            raise ValueError('В опыте отсутствует проверенный отпечаток источника или условий.')
        release=GoldenRelease(root)
        if manifest_sha256 is not None and manifest_sha256!=release.manifest_sha256:
            raise ValueError('Выпуск Golden Dataset изменился после выбора. Повторно выберите и проверьте набор.')
        if clip_id not in release.inputs:raise ValueError('Клип отсутствует в выбранном выпуске.')
        variant=next((v for v in release.variants[clip_id] if v['sha256']==source['sha256']),None)
        if variant is None:raise ValueError('Отпечаток исходника не соответствует медиавариантам клипа.')
        if end>variant['duration_s']+.001:raise ValueError('Сцена выходит за границы клипа.')
        if source.get('audio_stream_index') not in (None,variant['audio_stream_index']):
            raise ValueError('В опыте выбрана другая звуковая дорожка.')
        if session.get('audio_stream_index') not in (None,variant['audio_stream_index']):
            raise ValueError('Сеанс использовал другую звуковую дорожку.')
        result=score(release,clip_id,(start,end),session['utterances'])
        access=session.get('experiment') or {}
        changes=[{k:item[k] for k in ('previous','lookahead_s','position_s','applied_at') if k in item}
                 for item in access.get('changes',[])]
        execution=dict(session_id=session['session_id'],initial_lookahead_s=conditions.get('experiment',{}).get('lookahead_s'),
                       lookahead_s=access.get('lookahead_s'),lookahead_changes=changes,constant_lookahead=not changes)
        execution.update(snapshot=copy.deepcopy(experiment['execution'].get('snapshot',{})),environment=copy.deepcopy(session.get('execution_environment',{})))
        for key in ('audio_access_until_s','max_opened_until_s'):
            if key in access:execution[key]=access[key]
        stats=session.get('execution_stats',{})
        result['execution_diagnostics']={k:copy.deepcopy(stats[k]) for k in ('version','availability','calls','tokens','timing') if k in stats}
        result['execution_diagnostics'].setdefault('availability','not_recorded')
        result.update(experiment_id=experiment['experiment_id'],session_id=session['session_id'],
            profile=copy.deepcopy(conditions.get('profile')),configuration=copy.deepcopy(conditions.get('configuration')),
            subtitles=copy.deepcopy(conditions.get('subtitles')),subtitle_sources=copy.deepcopy(conditions.get('subtitle_sources',[])),
            conditions_sha256=experiment['conditions_sha256'],session_sha256=sha256(packed(session).encode()),
            source=dict(sha256=source['sha256'],variant=variant['kind'],audio_stream_index=variant['audio_stream_index'],
                        source_start_seconds=release.inputs[clip_id]['source_start_seconds']),range=copy.deepcopy(scene),
            reference=dict(dataset_id=release.manifest['dataset_id'],edition=release.manifest['edition'],clip_id=clip_id,
                           sha256=release.manifest['reference_sha256'],manifest_sha256=release.manifest_sha256,
                           files=dict(release.hashes)),protocol=copy.deepcopy(PROTOCOL),execution=execution,
            limitations=[
                'Оценка выполняется по пригодным полям опубликованного автоматического эталона; проверка человеком не обязательна.',
                'Сравнительная часть уже включена в reference.jsonl; она не добавляется повторно.',
                'Наложения эталонных реплик и обрезанные сценой интервалы исключены; разбиение и слияние выхода сопоставляются по времени.',
                'Полный пропуск ASR определяется наличием текста, а не правильностью отдельных слов; промежуточные гипотезы не оцениваются.',
                'Контроли ограничены опубликованными non_speech-окнами с запасом 0,6 с от речи и пения; это не сплошная акустическая сертификация корпуса.',
                'Первичные шесть метрик оценивают окончательные ответы и не доказывают ответ к сроку озвучки; моменты решений показаны отдельно.',
                'Пороги достаточного качества не заданы; общий балл и итоговая приёмка не рассчитываются.'])
        if changes:result['limitations'].append('H менялось в ходе опыта; нельзя трактовать результат как прогон с постоянным H. Для сравнения используйте весь журнал изменений.')
        return result
    except (KeyError,TypeError) as error:
        raise ValueError('Недостаточно данных снимка для независимой оценки.') from None
