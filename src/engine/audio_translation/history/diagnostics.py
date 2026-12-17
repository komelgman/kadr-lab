"""On-demand triage of recorded operations and the published revision in each generation."""
import json


def routing_summary(rows):
    """Only count translations that explicitly recorded routing, including in old archives."""
    from collections import Counter
    counts=Counter()
    actions={'extract_facts':Counter(),'check_translation':Counter()}
    for steps in rows:
        translated=next((s for s in steps if s.get('action')=='translate' and type(s.get('direct')) is bool),None)
        if translated is None:continue
        counts['covered']+=1
        for key in ('direct','dialogue_supplied','voice_supplied','facts_supplied'):
            counts[key]+=int(translated.get(key) is True)
        for step in steps:
            action=step.get('action')
            if action not in actions:continue
            code=step.get('status')
            if code=='skipped':code=step.get('reason')
            if code=='completed' and action=='check_translation':code=step.get('review_status')
            if code not in ('disabled','no_context','budget_or_cost','no_ready_audio','insufficient_time','unknown_cost','not_selected','resolved','low_risk',
                            'deadline','failed','completed','accepted','corrected','unresolved'):code='other'
            actions[action][code]+=1
            if step.get('focused') is True:counts['focused_extractions']+=1
    if not counts:return {}
    return dict(routing=dict(counts,extraction=dict(actions['extract_facts']),review=dict(actions['check_translation'])))


def summarize(history,sid,generation=None):
    params=(sid,) if generation is None else (sid,generation)
    scope='session_id=?' if generation is None else 'session_id=? AND generation=?'
    with history.lock:
        db=history.connection
        session=history._session(db,sid)
        if generation is not None:
            history._generation(db,session,generation)
        counts=dict(db.execute('SELECT status,count(*) FROM operations WHERE '+scope+' GROUP BY status',params))
        # Inserts share a serialized writer. UUID order is random within a clock tick.
        failures=db.execute(
            'SELECT o.id,o.generation,o.kind,o.stage,o.status,o.reason_code,o.duration_ms,w.from_s,w.to_s '
            'FROM operations o LEFT JOIN operation_windows w ON w.operation_id=o.id '
            "WHERE o.status IN ('failed','interrupted') AND "+scope+' ORDER BY o.started_at,o.rowid',params).fetchall()
        # Read only the diagnostic projection. Model prompts, user text and raw errors stay local.
        rows=db.execute(
            "SELECT m.generation,m.utterance_id,r.id,u.start_s,u.end_s,"
            "json_extract(r.data_json,'$.translation_check.status') AS review,"
            "coalesce(json_extract(r.data_json,'$.react_v5.steps'),json_extract(r.data_json,'$.react_v4.steps')) AS steps "
            "FROM generation_utterances m JOIN utterances u USING(session_id,utterance_id) "
            "JOIN replica_revisions r ON r.id=m.current_revision_id "
            "WHERE m.session_id=?"+(' AND m.generation=?' if generation is not None else '')+
            ' ORDER BY m.generation,u.start_s,m.utterance_id',params).fetchall()

    groups={}
    def add(signal,stage,kind,code,example):
        key=(signal,stage,kind,code)
        group=groups.setdefault(key,dict(signal=signal,stage=stage,kind=kind,code=code,count=0,examples=[]))
        group['count']+=1
        if len(group['examples'])<5:
            group['examples'].append(example)

    for op in failures:
        example=dict(generation=op['generation'],operation_id=op['id'],duration_ms=op['duration_ms'])
        if op['from_s'] is not None:
            example['media_range']=dict(from_s=op['from_s'],to_s=op['to_s'])
        add('operation_'+op['status'],op['stage'],op['kind'],op['reason_code'],example)
    routes=[]
    for row in rows:
        example=dict(generation=row['generation'],utterance_id=row['utterance_id'],revision_id=row['id'],
                     media_range=dict(from_s=row['start_s'],to_s=row['end_s']))
        steps=json.loads(row['steps'] or '[]')
        routes.append(steps)
        if row['review']=='unresolved':
            add('translation_unresolved','translation','check_translation',None,example)
        if any(step.get('action')=='finish' and step.get('late') is True and
               step.get('deadline_kind')=='target' for step in steps):
            add('text_deadline_missed','translation','finish',None,example)
        if row['review']=='corrected':
            add('translation_changed','translation','check_translation',None,example)
    return dict(session_id=sid,generation=generation,operation_count=sum(counts.values()),**routing_summary(routes),
                cancelled_operations=counts.get('cancelled',0),utterance_count=len(rows),
                partial=bool(session['partial'] or session['archive_status']=='interrupted'),
                groups=sorted(groups.values(),key=lambda group:(group['signal']=='translation_changed',-group['count'])))
