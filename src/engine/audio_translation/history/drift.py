"""Read only aggregated signals from closed V5 sessions. Never read transcript fields."""
import argparse
from collections import defaultdict
from engine.audio_translation.history.diagnostics import routing_summary
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import sqlite3
import time

SIGNALS=('late','failed','changed')


def aggregate(baseline,current):
    def group(rows):
        buckets=defaultdict(list)
        for version,source,language,overlap,*values in rows:
            buckets[version,language,overlap].append((source,values))
        def summarize(items):
            observed=[(s,v) for s,v in items if len(v)==len(SIGNALS) or v[len(SIGNALS)]]
            return dict(count=len(observed),missing=len(items)-len(observed),coverage=len(observed)/len(items),
                sources=len({source for source,_ in observed}),
                **routing_summary(v[4] for _,v in observed if len(v)>4),
                rates={k:sum(bool(v[i]) for _,v in observed)/len(observed) for i,k in enumerate(SIGNALS)}
                      if observed else None)
        return {k:summarize(v) for k,v in buckets.items()}
    old,new=group(baseline),group(current)
    result=[]
    for key in sorted(set(old)|set(new)):
        before,after=old.get(key),new.get(key)
        delta=({k:round(after['rates'][k]-before['rates'][k],5) for k in SIGNALS}
               if before and after and before['count'] and after['count'] else None)
        result.append(dict(profile=key[0],language=key[1],overlap=key[2],
                           baseline=before,current=after,delta=delta))
    return result


def scan(path,client,days,now):
    # JSON paths constrain this read to controlled metadata, even for detailed recordings.
    query="""
    SELECT s.ended_at,p.config_hash,src.signature_json,
      coalesce(json_extract(r.data_json,'$.react_v5.language'),'unknown'),
      coalesce(json_extract(r.data_json,'$.overlap'),-1),
      EXISTS(SELECT 1 FROM json_each(r.data_json,'$.react_v5.steps') t
             WHERE json_extract(t.value,'$.late')=1),
      EXISTS(SELECT 1 FROM json_each(r.data_json,'$.react_v5.steps') t
             WHERE json_extract(t.value,'$.status')='failed'),
      json_extract(r.data_json,'$.translation_check.status')='corrected',
      coalesce(json_array_length(r.data_json,'$.react_v5.steps'),0)>0,
      json_extract(r.data_json,'$.react_v5.steps')
    FROM sessions s JOIN profile_snapshots p ON p.id=s.profile_id
    JOIN sources src ON src.session_id=s.id
    JOIN generation_utterances u ON u.session_id=s.id
    JOIN replica_revisions r ON r.id=u.current_revision_id
    WHERE s.client=? AND s.archive_status='closed' AND s.partial=0
      AND json_extract(p.config_json,'$.policy')='react_v5'
      AND julianday(s.ended_at)>=julianday(?) AND julianday(s.ended_at)<julianday(?)
    """
    periods=[[],[]]
    db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=2)
    try:
        for ended,*row in db.execute(query,(client,(now-timedelta(days=2*days)).isoformat(),now.isoformat())):
            row[-1]=json.loads(row[-1] or '[]')
            periods[int(datetime.fromisoformat(ended)>=now-timedelta(days=days))].append(row)
    finally:db.close()
    return aggregate(*periods)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('history',type=Path)
    p.add_argument('--client',choices=['lab','kadr'],default='lab')
    p.add_argument('--days',type=int,default=7)
    p.add_argument('--interval',type=int,default=0,help='Seconds between automatic local snapshots. Zero runs once.')
    args=p.parse_args()
    if args.days<1 or args.interval<0:p.error('Invalid period')
    while True:
        now=datetime.now(timezone.utc)
        data=scan(args.history,args.client,args.days,now)
        print(json.dumps(dict(as_of=now.isoformat(),days=args.days,groups=data)),flush=True)
        if not args.interval:break
        time.sleep(args.interval)


if __name__=='__main__':main()
