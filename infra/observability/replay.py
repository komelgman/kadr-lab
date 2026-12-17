"""Local CLI for offline copies of Kadr history. The lab uses its HTTP history adapter."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from lab.features.history.telemetry import MAX_OPERATIONS, export


from lab.features.history.continuity import from_report
from lab.features.processing.continuity import read


def collect(path, session=None, reports=()):
    where = "1=1"
    args = []
    if session is not None:
        if not session.strip():
            raise ValueError("Укажите непустой идентификатор для --session.")
        where += " AND s.id=?"
        args.append(session)
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        candidates = db.execute("SELECT count(*) FROM sessions s WHERE "+where,args).fetchone()[0]
        where += """ AND s.archive_status='closed' AND s.partial=0
                     AND EXISTS (SELECT 1 FROM operations o WHERE o.session_id=s.id)
                     AND NOT EXISTS (SELECT 1 FROM operations o WHERE o.session_id=s.id
                                     AND (o.duration_ms IS NULL OR o.ended_at IS NULL))"""
        rows = db.execute("""
            SELECT o.session_id sid, o.id, o.generation, o.kind, o.stage, o.started_at, o.ended_at,
                   o.duration_ms, o.status, o.error_type, c.parent_id, c.attempt,
                   CASE WHEN o.kind IN ('queue.v5_publication','queue.v4_publication') AND o.status='succeeded'
                        THEN json_extract(o.details_json,'$.result.ready_until_s') END ready_s
            FROM operations o JOIN sessions s ON s.id=o.session_id
            LEFT JOIN operation_context c ON c.operation_id=o.id
            WHERE """ + where + " ORDER BY o.session_id,o.started_at,o.id LIMIT ?", [*args,MAX_OPERATIONS+1]).fetchall()
        if len(rows)>MAX_OPERATIONS:
            raise ValueError("More than 250000 operations. Select one session or use a shorter period in the lab.")
        totals = db.execute("""
            SELECT sum(json_extract(g.snapshot_json,'$.execution_stats.tokens.completion')) completion,
                   sum(json_extract(g.snapshot_json,'$.execution_stats.tokens.reported_calls')) reported_calls
            FROM generations g JOIN sessions s ON g.session_id=s.id
            WHERE """ + where,args).fetchone()
    rows = [dict(r) for r in rows]
    ids = {r["sid"] for r in rows}
    players = {sid:read(path.parent.parent,sid) for sid in ids} if path.parent.name=="history" else {}
    for file in reports:
        sid,player = from_report(file)
        if sid not in ids or players.get(sid):
            raise ValueError("Сеанс отчёта отсутствует в выборке или уже имеет данные плеера.")
        players[sid] = player
    return rows,dict({k:totals[k] for k in totals.keys() if totals[k] is not None},
                     players=players,skipped=candidates-len(ids))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("--session",help="Restrict import to this session ID")
    parser.add_argument("--local-mpv-report",action="append",default=[],type=Path,
                        help="Completed MPVWatch benchmark for a local file, may be repeated")
    parser.add_argument("--send",action="store_true",help="Send only to 127.0.0.1:14318")
    options=parser.parse_args()
    try:
        result=export(*collect(options.archive, options.session, options.local_mpv_report), send=options.send)
    except (ValueError,sqlite3.Error,OSError,KeyError,TypeError) as error:
        parser.exit(1, str(error)+"\n")
    print(json.dumps(result,indent=2))
    if result["batch"]:
        print(f"http://127.0.0.1:13000/d/kadr-replay?var-batch={result['batch']}&from={result['from_ms']}&to={result['to_ms']}")
    else:
        print("Dry run. Nothing sent.")
