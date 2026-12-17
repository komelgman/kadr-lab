"""Optional, local MPV measurements. No IO in the player sampling path."""
import json
import math
import re
import threading
import time
from pathlib import Path

CAUSES = ("source", "audio", "mixed", "unknown")


def number(value):
    return type(value) in (float,int) and 0 <= value < 2**53 and math.isfinite(value)


def path(directory, sid):
    if directory and isinstance(sid,str) and re.fullmatch("[0-9a-f]{32}",sid):
        return Path(directory)/"history"/"playback"/(sid+".json")


def read(directory, sid):
    file = path(directory,sid)
    if not file or not file.is_file():
        return None
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
        if d["version"] != 1 or not number(d["observed"]) or not d["observed"]:
            return None
        stops = [(cause,pos,length) for cause,pos,length in d["stops"]
                 if cause in CAUSES and number(pos) and number(length)]
        if len(stops) != len(d["stops"]):
            return None
        fields = {"t","video","audio","rate","mbps","ready","generation","segment","pos","remaining"}
        points = [{k:v for k,v in p.items() if k in fields and number(v)} for p in d["points"]]
        if not all({"t","rate","pos","generation"} <= p.keys() for p in points):
            return None
        return dict(observed=d["observed"], stops=stops, points=points)
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return None


def remove(directory,sid):
    file = path(directory,sid)
    if file:
        file.unlink(missing_ok=True)


class Monitor:
    def __init__(self,directory):
        self.directory = directory
        self.done = threading.Event()
        self.speed = self.file = self.previous = self.open_stop = None
        self.started = False
        self.segment = 0
        self.observed = 0.
        self.points, self.stops = [], []

    def start_torrent(self,client,digest):
        def poll():
            while not self.done.is_set():
                try:
                    info = client.request(dict(action="get",hash=digest),timeout=2)
                    speed = info.get("download_speed") if isinstance(info,dict) else None
                    self.speed = (time.monotonic(),speed) if number(speed) else None
                except (OSError,ValueError,RuntimeError):
                    self.speed = None
                if self.done.wait(2):
                    return
        threading.Thread(target=poll,daemon=True,name="torrserver-stats").start()

    def _finish_stop(self):
        if self.open_stop:
            cause,pos,start = self.open_stop
            if self.observed > start:
                self.stops.append((cause,pos,round(self.observed-start,4)))
            self.open_stop = None

    def reset(self):
        if self.started:
            self.segment += 1
        self._finish_stop()
        self.previous = None
        self.started = False

    def observe(self,now,state,snapshot,intent,held):
        file = path(self.directory,state.get("session_id"))
        pos = snapshot.get("time-pos")
        gen = state.get("generation")
        if (not file or (self.file and self.file!=file) or not number(gen)
                or not number(pos) or self.done.is_set() or state.get("state")=="failed"):
            self.reset()
            return
        self.file = file
        if self.previous:
            last,old_gen = self.previous
            if old_gen!=gen or not 0 <= now-last <= 3:
                self.reset()
            else:
                self.observed += now-last
        if not intent:
            self.reset()
            return
        cache = snapshot.get("paused-for-cache")
        if held and state.get("waiting_reason")=="source_data":
            cause = "source"
        elif cache is True:
            cause = "mixed" if held else "source"
        elif held:
            cause = "audio" if cache is False else "unknown"
        else:
            cause = None
        if not self.started and cause:
            return
        self.started = True
        self.previous = (now,gen)
        changed = bool(cause)!=bool(self.open_stop)
        if not cause:
            self._finish_stop()
        elif not self.open_stop:
            self.open_stop = (cause,pos,self.observed)
        elif self.open_stop[0]!=cause:
            self.open_stop = ("mixed",*self.open_stop[1:])
        rate = snapshot.get("speed")
        if not number(rate) or not rate:
            rate = 1
        if self.points and not changed:
            last = self.points[-1]
            if self.segment==last["segment"] and rate==last["rate"] and self.observed-last["t"] < 1:
                return
        point = dict(t=round(self.observed,4),pos=round(pos,3),rate=rate,generation=gen,segment=self.segment)
        ready = state.get("ready_until_s")
        if number(ready):
            point.update(ready=ready,audio=round(max(0,ready-pos),3))
        depth = snapshot.get("demuxer-cache-duration")
        if number(depth):
            point["video"] = round(depth,3)
        duration = state.get("source_duration_s")
        if number(duration):
            point["remaining"] = max(0,duration-pos)
        speed = self.speed
        if speed and 0<=now-speed[0]<=5:
            point["mbps"] = round(speed[1]/1e6,4)
        self.points.append(point)

    def close(self):
        if self.done.is_set():
            return
        self.done.set()
        self._finish_stop()
        if not self.file or self.observed<=0:
            return
        try:
            self.file.parent.mkdir(parents=True,exist_ok=True)
            data = dict(version=1,observed=self.observed,points=self.points,stops=self.stops)
            self.file.write_text(json.dumps(data,separators=(",",":"),allow_nan=False),encoding="utf-8")
        except (OSError,ValueError):
            # An unavailable recorder must never prevent release of the player.
            return
