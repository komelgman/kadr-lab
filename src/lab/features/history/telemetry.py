"""Read completed lab history only. No dependency on the inference process or OTel SDK."""
import hashlib
import json
import math
import re
import secrets
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from lab.features.history.continuity import series, summarize, charts
from lab.features.processing.continuity import read

BASE = "http://127.0.0.1:14318/v1/"
FIELDS = ("generation", "kind", "stage", "started_at", "ended_at", "duration_ms",
          "status", "error_type", "parent_id", "attempt")
MAX_OPERATIONS = 250_000
MODEL_NAMES = {
    "llm.v5_reason":"Reason", "llm.v5_translation":"Перевод", "llm.v5_reconcile":"Сверка",
    "llm.v4_reason":"Reason", "llm.v4_translation":"Перевод", "llm.v4_reconcile":"Сверка",
    "llm.eo_check":"Проверка EO", "llm.eo_retry":"Доработка EO", "llm.eo_recheck":"Перепроверка",
    "model.separation":"Разделение", "model.source_analysis":"Анализ голоса",
    "model.asr":"Распознавание", "model.tts":"Синтез", "model.tts_warmup":"Прогрев TTS",
}


def ns(value):
    dt = datetime.fromisoformat(value).astimezone(timezone.utc)
    return int(dt.timestamp()) * 10**9 + dt.microsecond * 1000


def tag(value):
    return value if value and re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", value) else "unknown"


def attrs(**items):
    return [dict(key=k, value=dict(stringValue=str(v))) for k,v in items.items() if v is not None]


def identifier(value, digits=16):
    return hashlib.sha256(value.encode()).hexdigest()[:digits]


def pages(fetch, **filters):
    while True:
        result = fetch(filters)
        yield from result["items"]
        if not result.get("next_cursor"):
            return
        if filters.get("cursor") == result["next_cursor"]:
            raise ValueError("Не удалось перейти к следующей странице истории.")
        filters["cursor"] = result["next_cursor"]


def selection(engine, args):
    fields = set(args) - {"confirm"}
    if fields == {"session_id"}:
        sid = args["session_id"]
        if not isinstance(sid, str) or not re.fullmatch("[0-9a-f]{32}", sid):
            raise ValueError("Выберите сеанс.")
        session = engine.history_session(sid)
        items = [dict(session, history_status=session["history"]["status"])]
    elif fields == {"started_from", "started_before"}:
        filters = {k: args[k] for k in fields}
        try:
            start, end = [datetime.fromisoformat(filters[k]) for k in ("started_from","started_before")]
            if not start.tzinfo or not end.tzinfo or start >= end:
                raise ValueError()
        except (ValueError, TypeError):
            raise ValueError("Проверьте даты начала и конца периода.") from None
        items = pages(engine.history_list, limit=100, **filters)
    else:
        raise ValueError("Выберите один сеанс или период.")
    ids, skipped = [], 0
    for item in items:
        if item["archive_status"] == "closed" and item["history_status"] == "saved":
            ids.append(item["session_id"])
        else:
            skipped += 1
    return sorted(ids), skipped


def read_history(engine, ids):
    # Each operation may have multiple events and page bindings. Never retain raw inputs.
    rows, totals = [], Counter()
    totals["players"] = {}
    for sid in ids:
        view = engine.history_session(sid)
        if view["archive_status"] != "closed" or view["history"]["status"] != "saved":
            raise ValueError("Архив изменился. Выберите сеансы заново.")
        seen, start = set(), len(rows)
        for item in pages(lambda f: engine.history_trace(sid, f), limit=200):
            op = item.get("operation")
            if not op or op["id"] in seen:
                continue
            seen.add(op["id"])
            rows.append(dict({k: op.get(k) for k in FIELDS}, sid=sid, id=op["id"]))
            if op["kind"] in ("queue.v5_publication","queue.v4_publication") and op["status"]=="succeeded":
                rows[-1]["ready_s"] = ((op.get("details") or {}).get("result") or {}).get("ready_until_s")
            if len(rows)>MAX_OPERATIONS:
                raise ValueError("Больше 250 000 операций. Выберите меньший период.")
        if not seen or any(not r["ended_at"] or r["duration_ms"] is None
                           or (r["parent_id"] and r["parent_id"] not in seen) for r in rows[start:]):
            del rows[start:]
            totals["skipped"] += 1
            continue
        player = read(getattr(engine,"directory",None),sid)
        if player:
            totals["players"][sid] = player
        for g in view["generations"]:
            snap = view if g["generation"] == view["generation"] else engine.history_session(sid,g["generation"])
            tokens = snap.get("execution_stats",{}).get("tokens",{})
            for key in ("completion", "reported_calls"):
                if isinstance(tokens.get(key), int):
                    totals[key] += tokens[key]
    return rows, totals


def percentile(values, percent):
    return sorted(values)[math.ceil(percent*len(values)/100)-1]


def aggregates(rows, totals):
    status = Counter(r["status"] for r in rows)
    calls = [r for r in rows if r["kind"].startswith("llm.")]
    values = dict(sessions=len({r["sid"] for r in rows}),operations=len(rows),
                  failures=status["failed"],cancelled=status["cancelled"],llm_calls=len(calls),
                  output_tokens=totals.get("completion"),reported_calls=totals.get("reported_calls",0),
                  missing_usage=max(0,len(calls)-totals.get("reported_calls",0)))
    if calls:
        spans = defaultdict(list)
        for r in calls:
            spans[r["sid"]].append(r)
        # Exclude offline gaps between distinct archived sessions.
        window = sum(max(ns(r["ended_at"]) for r in group) - min(ns(r["started_at"]) for r in group)
                     for group in spans.values())/1e9
        for p in (50,95):
            values[f"llm_p{p}_ms"] = percentile([r["duration_ms"] for r in calls],p)
        if window>0:
            values["llm_rps"] = len(calls)/window
            if totals.get("completion") is not None:
                values["observed_tokens_per_second"] = totals["completion"]/window
    return values


def playback_sessions(rows, players):
    groups = defaultdict(list)
    for row in rows:
        groups[row["sid"]].append(row)
    ordered = sorted(groups, key=lambda sid:min(r["started_at"] for r in groups[sid]))
    return {f"{i:02}":series(groups[sid], players.get(sid)) for i,sid in enumerate(ordered,1)}


def playback_packets(views, batch, now):
    names = dict(source="Данные",audio="Озвучка",mixed="Смешанная",unknown="Не определена")
    resource = dict(attributes=attrs(**{"service.name":"kadr-playback","kadr.batch":batch}))
    for label,view in views.items():
        for chart,records in charts(view,names):
            for pos in range(0,len(records),256):
                entries = []
                for i,record in enumerate(records[pos:pos+256],pos):
                    entries.append(dict(timeUnixNano=str(now-len(records)+i),
                        attributes=attrs(archive=label,chart=chart),
                        body=dict(stringValue=json.dumps(record,ensure_ascii=False,allow_nan=False))))
                yield "logs",dict(resourceLogs=[dict(resource=resource,scopeLogs=[
                    dict(scope=dict(name="kadr.playback"),logRecords=entries)])])


def gauges(rows, values, batch, now, views):
    points = defaultdict(list)
    def emit(name, number, **labels):
        if number is not None:
            points[name].append(dict(attributes=attrs(batch=batch,**labels),
                                     timeUnixNano=str(now),asDouble=float(number)))
    for label,view in views.items():
        for key,value in summarize(view).items():
            emit(key,value,archive=label)
    for key,value in values.items():
        emit(key,value)
    groups, sessions = defaultdict(list), defaultdict(list)
    for row in rows:
        sessions[row["sid"]].append(row)
        if row["kind"].startswith(("llm.","model.")):
            groups[tag(row["kind"])].append(row)
    for kind, group in groups.items():
        emit("model_calls",len(group),operation=kind,title=MODEL_NAMES.get(kind,kind))
        emit("model_p95_ms",percentile([r["duration_ms"] for r in group],95),operation=kind,title=MODEL_NAMES.get(kind,kind))
    for (kind,error),n in Counter((tag(r["kind"]),tag(r["error_type"])) for r in rows if r["status"]=="failed").items():
        emit("errors",n,operation=kind,error=error,title=MODEL_NAMES.get(kind,kind))
    for n,(sid,group) in enumerate(sorted(sessions.items(),key=lambda pair:min(r["started_at"] for r in pair[1])),1):
        label=f"{n:02}"
        recorded=min(r["started_at"] for r in group)[:19].replace("T"," ")
        trace=identifier(batch+":"+sid+":",32)
        emit("session",len(group),archive=label,recorded=recorded,trace=trace)
        calls=[r for r in group if r["kind"].startswith("llm.")]
        if calls:
            emit("session_p95_ms",percentile([r["duration_ms"] for r in calls],95),archive=label)
        emit("session_errors",sum(r["status"]=="failed" for r in group),archive=label)
    return [dict(name="kadr_archive_"+k,gauge=dict(dataPoints=v)) for k,v in points.items()]


def session_bounds(rows):
    window = {}
    for r in rows:
        a,b = ns(r["started_at"]),ns(r["ended_at"])
        lo,hi = window.get(r["sid"],(a,b))
        window[r["sid"]] = min(lo,a),max(hi,b)
    return window


def batches(rows, values, batch, now, window, views=None):
    views = views or {}
    index = {(r["sid"], r["id"]) for r in rows}
    if any((r["sid"],r["parent_id"]) not in index for r in rows if r["parent_id"]):
        raise ValueError("В архиве отсутствует родительская операция.")
    # Keep intervals within each session. Fit session end times into the replay window.
    latest = max(b for _,b in window.values())
    spread = latest - min(b for _,b in window.values())
    longest = max(b-a for a,b in window.values())
    horizon = max(0, min(2700*10**9, 3300*10**9-longest))
    replay_lag = {sid:(latest-b)*min(horizon,spread)//max(spread,1)
                  for sid,(_,b) in window.items()}
    resource = dict(attributes=attrs(**{"service.name":"kadr-replay","kadr.batch":batch}))
    scope = dict(name="kadr.archive")
    errors, roots = [], set()
    for pos in range(0,len(rows),256):
        spans = []
        for r in rows[pos:pos+256]:
            prefix = batch+":"+r["sid"]+":"
            trace,root = identifier(prefix,32),identifier(prefix+"root")
            span = identifier(prefix+"op:"+r["id"])
            lo,hi = window[r["sid"]]
            offset = now-10**9-hi-replay_lag[r["sid"]]
            if trace not in roots:
                roots.add(trace)
                spans.append(dict(traceId=trace,spanId=root,name="kadr.archive.session",kind=1,
                    startTimeUnixNano=str(lo+offset),endTimeUnixNano=str(max(hi,lo+1)+offset),
                    attributes=attrs(synthetic="true",recorded_start=datetime.fromtimestamp(lo/1e9,timezone.utc).isoformat())))
            start = ns(r["started_at"])+offset
            end = max(start+1,ns(r["ended_at"])+offset)
            status,kind = tag(r["status"]),tag(r["kind"])
            fields = attrs(stage=tag(r["stage"]),generation=r["generation"],attempt=r["attempt"],
                           outcome=status,error_type=tag(r["error_type"]) if r["error_type"] else None,
                           recorded_start=r["started_at"],duration_ms=r["duration_ms"])
            parent = identifier(prefix+"op:"+r["parent_id"]) if r["parent_id"] else root
            spans.append(dict(traceId=trace,spanId=span,parentSpanId=parent,name=kind,kind=1,
                startTimeUnixNano=str(start),endTimeUnixNano=str(end),attributes=fields,
                status=dict(code={"failed":2,"interrupted":2,"succeeded":1}.get(status,0))))
            if status != "succeeded":
                detail = attrs(operation=kind,clock=r["started_at"][11:19],ms=round(r["duration_ms"]))
                errors.append(dict(traceId=trace,spanId=span,timeUnixNano=str(end),
                    severityNumber=13 if status=="cancelled" else 17,attributes=fields+detail,
                    body=dict(stringValue=f"{kind} · {tag(r['error_type']) if r['error_type'] else status}")))
        yield "traces",dict(resourceSpans=[dict(resource=resource,scopeSpans=[dict(scope=scope,spans=spans)])])
    errors.sort(key=lambda r:int(r["timeUnixNano"]))
    for pos in range(0,len(errors),256):
        yield "logs",dict(resourceLogs=[dict(resource=resource,
            scopeLogs=[dict(scope=scope,logRecords=errors[pos:pos+256])])])
    yield from playback_packets(views,batch,now)
    yield "metrics",dict(resourceMetrics=[dict(resource=resource,
        scopeMetrics=[dict(scope=scope,metrics=gauges(rows,values,batch,now,views))])])


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def export(rows, totals, send):
    if not rows or any(not r["ended_at"] or r["duration_ms"] is None for r in rows):
        raise ValueError("Нет завершённых операций или архив неполный.")
    if send:
        from .monitoring import ready
        if not ready():
            raise ValueError("Сначала запустите архивный мониторинг из раздела «История».")
    batch = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-")+secrets.token_hex(3)
    client = build_opener(ProxyHandler({}),LocalOnly())
    result = aggregates(rows,totals)
    views = playback_sessions(rows,totals.get("players",{}))
    result.update(pace_sessions=sum(bool(v["bins"]) for v in views.values()),
                  player_sessions=sum(bool(v.get("observed")) for v in views.values()))
    now = time.time_ns()
    bounds = session_bounds(rows)

    hours=max(1,math.ceil((max(b-a for a,b in bounds.values())/1e9+300)/3600))
    counts = Counter()
    for signal,envelope in batches(rows,result,batch,now,bounds,views):
        raw = json.dumps(envelope,allow_nan=False,separators=(",",":")).encode()
        if send:
            req = Request(BASE+signal,data=raw,headers={"Content-Type":"application/json"})
            try:
                with client.open(req,timeout=20) as response:
                    reply = json.loads(response.read(65536) or b"{}")
            except (OSError, ValueError) as exc:
                raise ValueError("Передача не завершена. Проверьте локальный контейнер на порту 14318.") from exc
            if any(v not in ("0",0,"") for v in reply.get("partialSuccess",{}).values()):
                raise ValueError("Коллектор принял только часть данных.")
        counts[signal]+=1
    return dict(result,packets=dict(counts),batch=batch if send else None,
                skipped=totals.get("skipped",0),
                from_ms=now//10**6-hours*3600000, to_ms=now//10**6+5000)


def dispatch(engine, args):
    ids,skipped = selection(engine,args)
    selection_id = identifier(",".join(ids),32)
    if "confirm" not in args:
        return dict(sessions=len(ids),skipped=skipped,selection=selection_id)
    if not ids or args["confirm"] != selection_id:
        raise ValueError("Состав архива изменился. Повторите отбор.")
    rows,totals = read_history(engine,ids)
    totals["skipped"] += skipped
    return export(rows,totals,send=True)
