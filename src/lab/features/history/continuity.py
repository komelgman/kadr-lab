"""Time-weighted preparation rate and measured player waiting, by archived session."""
from collections import defaultdict
from datetime import datetime
import json
from lab.features.processing.continuity import CAUSES, number


def from_report(file):
    """Import a complete, constant-rate local-file MPVWatch benchmark."""
    r = json.loads(file.read_text(encoding="utf-8-sig"))
    if (r.get("controller")!="MPVWatch" or r.get("ok") is not True or not r.get("telemetry")
            or not number(r.get("rate")) or not r["rate"] or not number(r.get("played_s"))
            or r.get("origin_s")!=0 or not r["played_s"] or not number(r.get("seconds"))
            or abs(r["seconds"]-r["played_s"])>.5/44100 or r.get("stop")=="last_eo"
            or not r.get("blocks") or any(p.get("paused") is not False or p.get("rate")!=r["rate"]
                                    for p in r["telemetry"])):
        raise ValueError("Нужен полный MPVWatch-отчёт локального файла с постоянной скоростью.")
    stops = [("audio",s["at_s"],s["duration_s"]) for s in r["stalls"]]
    if not all(number(p) and number(t) for _,p,t in stops):
        raise ValueError("Неверные измерения остановок в отчёте.")
    points = [dict(t=b["elapsed_s"]-r["blocks"][0]["elapsed_s"],audio=b["lead_s"],rate=r["rate"],
                   pos=b["ready_s"]-b["lead_s"],ready=b["ready_s"],generation=r["generation"])
              for b in r["blocks"]]
    if not all(number(v) for p in points for v in p.values()):
        raise ValueError("Неверные измерения буфера в отчёте.")
    return r["sid"],dict(points=points,stops=stops,benchmark=True,observed=r["played_s"]/r["rate"]+sum(t for _,_,t in stops))


def series(rows, player):
    data = dict(player or {})
    groups = defaultdict(list)
    for row in rows:
        if number(row.get("ready_s")):
            groups[row["generation"]].append((datetime.fromisoformat(row["ended_at"]).timestamp(),row["ready_s"]))
    if not groups or data.get("benchmark"):
        groups.clear()
        for p in data.get("points",[]):
            if "ready" in p:
                g = groups[p["generation"],p.get("segment",0)]
                if not g or g[-1][1]!=p["ready"]:
                    g.append((p["t"],p["ready"]))
        data["sampled"] = not data.get("benchmark")
    bins = []
    total = 0.
    for gen,items in sorted(groups.items()):
        points = sorted(items)
        start,first = points[0]
        duration = points[-1][0]-start
        if duration<=0 or any(b[1]<a[1] for a,b in zip(points,points[1:])):
            continue
        index,prev,ready = 0,start,first
        while prev < points[-1][0]:
            end = min(prev+10,points[-1][0])
            while index+1<len(points) and points[index+1][0]<=end:
                index += 1
            change = points[index][1]-ready
            bins.append(dict(t=round(total,3),pace=change/(end-prev),seconds=end-prev))
            total += end-prev
            prev,ready = end,points[index][1]
    data["bins"] = bins
    return data


def summarize(data):
    out = {}
    bins = data.get("bins",[])
    if bins:
        out["measurement"] = 2 if data.get("benchmark") else 1 if data.get("sampled") else 0
        secs = sum(p["seconds"] for p in bins)
        out["pace"] = sum(p["pace"]*p["seconds"] for p in bins)/secs
        # Same preparation windows at all three reference speeds, independent of playback.
        for limit, name in ((1,"one"), (2,"two"), (3,"three")):
            below = sum(p["seconds"] for p in bins if p["pace"] < limit)
            out[f"below_{name}_pct"] = 100*below/secs
        out["sampled"] = int(data.get("sampled",False))
    if not data.get("observed"):
        return out
    stops = data["stops"]
    seconds = sum(s[2] for s in stops)
    out.update(pause_count=len(stops), pause_s=seconds, pause_pct=100*seconds/data["observed"],
               longest_s=max((s[2] for s in stops),default=0))
    for cause in CAUSES:
        out[cause+"_count"] = sum(1 for s in stops if s[0]==cause)
    points = data["points"]
    rates = {p["rate"] for p in points}
    if len(rates)==1:
        out["rate"] = rates.pop()
    depths,low = 0.,0.
    for i,p in enumerate(points):
        if "video" in p and p.get("remaining",0)>12:
            dt = (points[i+1]["t"] if i+1<len(points) else data["observed"])-p["t"]
            depths += dt
            if p["video"]<=12:
                low += dt
    if depths>0:
        out["low_cache_pct"] = 100*low/depths
    return out


def charts(view, names):
    def clock(seconds):
        m,s=divmod(int(seconds),60)
        return f"{m:02}:{s:02}"
    stops = view.get("stops",[])
    yield "pause",[dict(n=i,video=clock(pos),pos=round(pos,3),duration=round(d,3),cause=names[c])
                   for i,(c,pos,d) in enumerate(stops,1)]
    rows = view["bins"]
    step = max(1,(len(rows)+99)//100)
    tempo = []
    for i in range(0,len(rows),step):
        group = rows[i:i+step]
        mean = sum(p["pace"]*p["seconds"] for p in group)/sum(p["seconds"] for p in group)
        tempo.append(dict(seq=i,clock=clock(group[0]["t"]),pace=round(mean,3)))
    yield "tempo",tempo

    # The pause chart follows film position. The two buffers follow the viewer's clock.
    samples = view.get("points",[])
    if not samples:
        return
    last = max(p["pos"] for p in samples)
    if view.get("benchmark"):
        last = max(last,samples[-1]["ready"])
    last = max([last]+[p for _,p,_ in stops])
    step = max(5,5*(int(last)//450+1))
    buckets = [dict(seq=t,clock=clock(t),**dict.fromkeys(CAUSES,0)) for t in range(0,int(last)+1,step)]
    for cause,pos,duration in stops:
        buckets[int(pos)//step][cause] += round(duration,3)
    yield "pausemap",buckets

    step = max(1,int(samples[-1]["t"])//100+1)
    groups = defaultdict(list)
    for p in samples:
        groups[int(p["t"])//step].append(p)
    points = []
    for index in range(max(groups)+1):
        entry = dict(seq=index,clock=clock(index*step))
        for key in ("video","audio","mbps","rate"):
            vals=[p[key] for p in groups[index] if key in p]
            if vals:
                entry[key]=round(sum(vals)/len(vals) if key=="mbps" else min(vals),3)
        points.append(entry)
    yield "buffer",points
    if any("mbps" in p for p in points):
        yield "torrent",points
