"""Playback stops and buffer depth are measured at the player, separately from synthesis."""
import unittest
import tempfile
from pathlib import Path
from lab.features.processing.continuity import Monitor, read, remove
from lab.features.history.continuity import summarize, series


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.directory = Path(self.root.name)
        self.sid = "a"*32
        self.monitor = Monitor(self.directory)

    def sample(self, t, pos, cache=False, held=False, reason=None, intent=True,
               generation=1, ahead=12, rate=2, ready=35):
        state = dict(session_id=self.sid, generation=generation, ready_until_s=ready,
                     waiting_reason=reason, source_duration_s=300)
        snapshot = {"paused-for-cache":cache, "time-pos":pos, "speed":rate,
                    "demuxer-cache-duration":ahead}
        self.monitor.observe(t, state, snapshot, intent, held)

    def test_manual_pause_startup_seek_and_distinct_stops(self):
        self.sample(0,0,held=True)
        self.sample(5,0)
        self.sample(6,2,cache=True)
        self.sample(7,2,cache=True)
        self.sample(8,2)
        self.sample(9,4,held=True)
        self.sample(10,4)
        self.sample(11,6,intent=False)
        self.sample(19,6,intent=False)
        self.sample(20,6)
        self.sample(21,8,held=True,reason="source_data")
        self.sample(22,8,held=True)
        self.sample(23,8)
        self.sample(24,10)
        self.sample(24.1,50,generation=2,held=True)
        self.sample(25,50,generation=2)
        self.sample(26,52,generation=2)
        self.monitor.close()
        data = read(self.directory,self.sid)
        self.assertEqual([("source",2,2),("audio",4,1),("mixed",8,2)], data["stops"])
        self.assertEqual(11,data["observed"])
        self.assertEqual(12,data["points"][0]["video"])
        self.assertEqual(35,data["points"][0]["audio"])
        self.assertEqual(2,data["points"][0]["rate"])
        summary = summarize(data)
        self.assertAlmostEqual(100*5/11,summary["pause_pct"])
        self.assertEqual(3,summary["pause_count"])
        self.assertEqual(100,summary["low_cache_pct"])
        remove(self.directory,self.sid)
        self.assertIsNone(read(self.directory,self.sid))

    def test_no_signal_is_not_zero_and_session_end_is_excluded(self):
        self.sample(0,0,ahead=None)
        self.sample(1,2,held=True,cache=True,ahead=None)
        self.sample(2,2,ahead=None)
        self.monitor.close()
        d = read(self.directory,self.sid)
        self.assertEqual([("mixed",2,1)],d["stops"])
        self.assertNotIn("low_cache_pct",summarize(d))
        self.assertNotIn("pause_count",summarize({}))

    def test_thresholds_are_cumulative_strict_and_weighted_by_preparation_time(self):
        from lab.features.history.continuity import charts
        bins = [dict(t=i*10, seconds=seconds, pace=pace)
                for i,(seconds,pace) in enumerate([(10,0.5),(10,1),(10,2),(10,3),(5,2.5)])]
        values = summarize(dict(bins=bins))
        for name,seconds in [("one",10),("two",20),("three",35)]:
            key = "below_"+name+"_pct"
            self.assertAlmostEqual(100*seconds/45,values[key])
            self.assertNotIn(key,summarize(dict(bins=[])))
        tempo = dict(charts(dict(bins=bins),{}))["tempo"]
        self.assertEqual([p["pace"] for p in bins],[p["pace"] for p in tempo])
        self.assertTrue(all("target" not in row for row in tempo))

    def test_nominal_playback_rate_does_not_choose_the_threshold_or_imply_a_pause(self):
        for rate in (1,2,3):
            data = dict(points=[dict(rate=rate)],observed=100,stops=[],
                        bins=[dict(pace=1.5,seconds=10),dict(pace=2.5,seconds=10)])
            values = summarize(data)
            self.assertEqual(values["rate"],rate)
            self.assertEqual([0,50,100],[values[k] for k in ("below_one_pct","below_two_pct","below_three_pct")])
            self.assertEqual(0,values["pause_pct"])

    def test_tempo_is_weighted_by_elapsed_time_without_startup_or_seek_gap(self):
        rows=[dict(generation=g,ready_s=r,ended_at=f"2026-01-01T00:{m:02}:{s:02}Z")
              for g,r,m,s in [(1,8,0,10),(1,18,0,15),(1,20,0,20),(2,100,4,0),(2,130,4,10)]]
        d=series(rows,None)
        self.assertAlmostEqual(42/20,summarize(d)["pace"])
        self.assertNotIn("pause_pct",summarize(d))
        self.assertEqual([1.2,3],[r["pace"] for r in d["bins"]])

    def test_cache_is_distinct_from_download_rate_and_omits_tail(self):
        self.monitor.speed=(0,2000000)
        self.sample(0,270)
        self.sample(1,272,ahead=15)
        self.sample(2,290,ahead=5)
        self.sample(3,292,ahead=4)
        self.monitor.close()
        d=read(self.directory,self.sid)
        self.assertEqual(2,d["points"][0]["mbps"])
        self.assertEqual(50,summarize(d)["low_cache_pct"])

    def test_mpv_uses_actual_hold_until_resume_and_records_download(self):
        from test_mpv_watch import Player,Engine
        from lab.features.processing.mpv import MPVWatch
        from unittest.mock import patch
        import threading
        engine,player=Engine(),Player()
        engine.view.update(session_id=self.sid,ready_until_s=12)
        player.values.update({"paused-for-cache":False,"demuxer-cache-duration":8})
        watch=MPVWatch(player,engine,"job",threading.Event(),lambda **kw:None,start_thread=False)
        watch.monitor=self.monitor
        with patch("time.monotonic",side_effect=[10,11,12,13,14]):
            watch.tick()
            player.values["time-pos"]=11.95
            watch.tick()
            engine.view["ready_until_s"]=12.4
            watch.tick()
            engine.view["ready_until_s"]=14
            watch.tick()
            player.values["paused-for-cache"]=True
            watch.tick()
        watch.close()
        self.assertEqual([("audio",11.95,2)],read(self.directory,self.sid)["stops"])

    def test_no_player_report_cannot_produce_zero_stalls(self):
        from lab.features.history import telemetry as t
        from test_telemetry import Archive
        class Blocks(Archive):
            def history_trace(self,sid,filters):
                rows=[]
                for i in (1,2):
                    row=super().history_trace(sid,{})["items"][0]
                    row["operation"].update(id=str(i),kind="queue.v4_publication" if i==1 else "queue.v5_publication",
                        ended_at=f"2026-01-01T13:02:0{i}Z",
                        details=dict(input={"secret":"PRIVATE"},result={"ready_until_s":i*2}))
                    rows.append(row)
                return dict(items=rows)
        rows,totals=t.read_history(Blocks(),[self.sid])
        self.assertNotIn("PRIVATE",str(rows))
        report=t.export(rows,totals,send=False)
        self.assertEqual(1,report["pace_sessions"])
        self.assertEqual(0,report["player_sessions"])

    def test_pause_histogram_keeps_separate_causes_and_missing_cache_samples(self):
        from lab.features.history.continuity import charts
        d = dict(stops=[("audio",5,1),("source",6,2),("mixed",16,3)],bins=[],
                 points=[dict(t=0,pos=0,video=12,rate=1),dict(t=4,pos=18,video=10,rate=1,mbps=2)])
        panels = dict(charts(d,dict(audio="A",source="S",mixed="M")))
        self.assertEqual(6,sum(sum(p[c] for c in ["audio","source","mixed","unknown"]) for p in panels["pausemap"]))
        self.assertEqual(5,len(panels["buffer"]))
        self.assertNotIn("video",panels["buffer"][2])
        self.assertEqual(2,panels["torrent"][-1]["mbps"])

    def test_no_measurement_has_no_pause_histogram(self):
        from lab.features.history.continuity import charts
        panels = dict(charts({"bins":[]},{}))
        self.assertFalse(panels.get("pausemap"))
        self.assertFalse(panels.get("torrent"))

    def test_sampled_rate_excludes_playout_tail_and_omitted_intervals(self):
        points=[dict(generation=1,segment=0,t=t,ready=min(60,10+5*t)) for t in range(60)]
        points.extend([dict(generation=1,segment=1,t=60+t,ready=200+5*t) for t in range(3)])
        d=summarize(series([],dict(points=points)))
        self.assertEqual(5,d["pace"])
        self.assertEqual(0,d["below_two_pct"])
        self.assertEqual(1,d["sampled"])
        self.assertNotIn("pace",summarize(series([],dict(points=points[20:55]))))

    def test_only_complete_pcm_benchmark_including_early_background_block(self):
        import json
        from lab.features.history.continuity import from_report
        file=self.directory/"report.json"
        r=dict(sid=self.sid,controller="MPVWatch",generation=1,ok=True,rate=2,
               telemetry=[dict(rate=2,paused=False)],played_s=8,seconds=20,origin_s=0,
               stalls=[],first_pcm_s=10,blocks=[dict(elapsed_s=9,lead_s=1,ready_s=1),
                                             dict(elapsed_s=20,lead_s=2,ready_s=20)])
        file.write_text(json.dumps(r))
        with self.assertRaises(ValueError):
            from_report(file)
        file.write_text(json.dumps(dict(r,played_s=20)))
        d=series([],from_report(file)[1])
        self.assertEqual(2,summarize(d)["measurement"])
        self.assertAlmostEqual(19/11,summarize(d)["pace"])

    def test_observer_validates_owner_without_stopping_torrserver(self):
        from unittest.mock import Mock,patch
        from lab.features.playback import managed
        owner=managed.ManagedTorrServer(None)
        owner.connection=managed.TorrServer(dict(torrserver_url="http://127.0.0.1:8090",username="",password=""))
        owner.process=Mock()
        owner.process.poll.return_value=None
        owner.port=8090
        owner.stop=Mock()
        client=owner._guarded_client()
        observer=owner.stats_client(client)
        with patch.object(managed,"listening",side_effect=ValueError("Unavailable")):
            with self.assertRaises(ValueError):
                observer.request(dict(action="get"))
            owner.stop.assert_not_called()
            with self.assertRaises(ValueError):
                client.check_owner()
            owner.stop.assert_called_once()
        owner.connection=None
        with self.assertRaises(ValueError):
            observer.check_owner()

    def test_missing_tempo_has_no_measurement_label(self):
        self.assertNotIn("measurement",summarize(series([],None)))

    def test_download_speed_and_video_depth_in_otlp_without_server_identity(self):
        import json,time,threading
        from unittest.mock import Mock
        from lab.features.history.telemetry import playback_packets
        seen=threading.Event()
        def answer(payload,timeout):
            seen.set()
            return {"download_speed":3500000,"hash":"SECRET"}
        client=Mock()
        client.request.side_effect=answer
        self.monitor.start_torrent(client,"SECRET")
        self.addCleanup(self.monitor.close)
        self.assertTrue(seen.wait(timeout=3))
        limit=time.monotonic()+2
        while not self.monitor.speed and time.monotonic()<limit:
            time.sleep(.01)
        start=time.monotonic()
        self.sample(start,0,ahead=11)
        self.sample(start+1,2,ahead=9,cache=True)
        self.sample(start+2,2,ahead=14)
        self.monitor.close()
        data=series([],read(self.directory,self.sid))
        packets=list(playback_packets({"01":data},"example",time.time_ns()))
        self.assertNotIn("SECRET",json.dumps(packets))
        out=[json.loads(r["body"]["stringValue"]) for _,packet in packets
             for r in packet["resourceLogs"][0]["scopeLogs"][0]["logRecords"]]
        self.assertTrue(any(p.get("mbps")==3.5 and p.get("video")==9 for p in out))
        self.assertEqual(1,summarize(data)["source_count"])
