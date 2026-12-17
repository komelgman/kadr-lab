"""Persistent history: privacy, provenance, ownership and restart."""
import copy
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

class HistoryTests(unittest.TestCase):
    def setUp(self):
        try:
            from engine.audio_translation.history.store import HistoryStore, HistoryError
        except ImportError:
            self.fail("Persistent HistoryStore is not implemented")
        self.Error=HistoryError
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.h=HistoryStore(self.root/"history",instance_id="first")
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.h.close)

    def begin(self,sid="a"*32,text=True,kind="file",client="lab"):
        payload=dict(client=client,mode="playback",source=dict(kind=kind,path=str(self.root/"movie.mp4"),audio_stream_index=1),
                     profile=dict(id="ru-single-voice-react",version="5"),
                     recording=dict(save_text=text,save_inputs=False,save_stage_audio=[]))
        view=dict(session_id=sid,generation=1,revision=1,state="ready",stage="recognition",
                  source_name="movie.mp4",source_duration_s=30,range=dict(from_s=10,to_s=14),
                  profile=payload["profile"],audio_stream_index=1,
                  utterances=[dict(utterance_id="u1",start_s=10.2,end_s=11.2,original_text="PRIVATE-SOURCE",
                      verified_text=None,translation_ru=None,status="recognized",clips=[])],
                  outputs={},completed_stages=["recognition"])
        self.h.begin(sid,payload,view,[1,2,3,4],config=dict(engine_version="test",api_key="DO-NOT-STORE"))
        return view

    def test_delete_only_finished_sessions_and_owned_files(self):
        import wave
        sid="a"*32
        view=self.begin(sid)
        other=self.begin("b"*32)
        source=self.root/"original.wav"
        with wave.open(str(source),"wb") as out:
            out.setparams((1,2,8000,0,"NONE","NONE"))
            out.writeframes(bytes(16000))
        item=dict(stage="mix",path=str(source),offset_s=10.2,duration_s=1)
        op=self.h.details.begin(sid,1,"model.asr","recognition",["u1"])
        self.h.details.finish(op,"succeeded",1,["u1"])
        aid=self.h.audio.publish(sid,1,item,allowed=True)["artifact_id"]
        obj=self.h.audio.directory/(aid+".wav")
        self.h.finish(sid,view,"closed")
        self.assertTrue(obj.is_file())
        result=self.h.delete_sessions([sid,other["session_id"]])
        self.assertEqual(result,dict(deleted=[sid],cleanup_pending=0))
        self.assertFalse(obj.exists())
        self.assertTrue(source.exists())
        self.assertEqual(self.h.snapshot(other["session_id"])["archive_status"],"active")
        with self.assertRaises(self.Error):self.h.snapshot(sid)
        self.assertEqual(self.h.connection.execute("SELECT COUNT(*) FROM profile_snapshots").fetchone()[0],1)
        self.assertFalse(self.h.connection.execute("PRAGMA foreign_key_check").fetchall())
        self.assertEqual(self.h.connection.execute("SELECT COUNT(*) FROM operations").fetchone()[0],0)
        self.assertEqual(self.h.delete_sessions([sid])["deleted"],[])

    def test_delete_rejects_malformed_batch_and_rolls_back(self):
        sid="a"*32
        self.h.finish(sid,self.begin(sid),"closed")
        for ids in (None,[],True,sid,[sid,"*"],[sid,False],[sid]*101):
            with self.assertRaises(self.Error):self.h.delete_sessions(ids)
        self.h.connection.execute("""CREATE TRIGGER abort_delete BEFORE DELETE ON sessions
            BEGIN SELECT RAISE(ABORT,'fail'); END""")
        with self.assertRaises(sqlite3.IntegrityError):self.h.delete_sessions([sid])
        self.assertEqual(self.h.snapshot(sid)["utterances"][0]["original_text"],"PRIVATE-SOURCE")

    def test_delete_protects_lab_experiment_stream_without_external_registry(self):
        experiment,ordinary="a"*32,"b"*32
        self.h.finish(experiment,self.begin(experiment,kind="pcm_stream"),"closed")
        self.h.finish(ordinary,self.begin(ordinary,kind="pcm_stream",client="kadr"),"closed")
        self.assertEqual(self.h.delete_sessions([experiment,ordinary])["deleted"],[ordinary])
        self.assertEqual(self.h.snapshot(experiment)["archive_status"],"closed")

    def test_delete_keeps_legacy_experiment_and_ignores_foreign_object_paths(self):
        sid,linked="a"*32,"b"*32
        view=self.begin(sid)
        self.h.finish(linked,self.begin(linked),"closed")
        db=self.h.connection
        db.execute("INSERT INTO experiments VALUES('exp','today','key','hash','{}','hash')")
        db.execute("INSERT INTO experiment_executions VALUES('exp',?,'today','{}')",(linked,))
        foreign=self.root/"keep.wav"
        foreign.write_bytes(b"source")
        self.h.audio.publish(sid,1,dict(stage="speech",duration_s=1),allowed=False)
        db.execute("UPDATE archive_artifacts SET object_ref=? WHERE session_id=?",(str(foreign),sid))
        self.h.finish(sid,view,"closed")
        self.assertEqual(self.h.delete_sessions([linked,sid]),dict(deleted=[sid],cleanup_pending=1))
        self.assertEqual(foreign.read_bytes(),b"source")
        self.assertEqual(self.h.snapshot(linked)["session_id"],linked)

    def test_interrupted_continuous_start_has_an_atomic_first_generation(self):
        sid="c"*32
        payload=dict(client="lab",mode="playback",source=dict(kind="file",path="video.mp4"),profile=dict(id="ru-single-voice-react",version="5"))
        view=dict(session_id=sid,generation=0,state="processing",stage="recognition",source_name="video.mp4",audio_start_s=12,
            playback=dict(position_s=12,rate=1,paused=True),audio_stream_index=1,utterances=[])
        self.h.begin(sid,payload,view,[1,2,3,4]);self.h.close()
        from engine.audio_translation.history.store import HistoryStore
        self.h=HistoryStore(self.root/"history",instance_id="after-crash");self.addCleanup(self.h.close)
        saved=self.h.snapshot(sid)
        self.assertEqual(saved["generation"],1)
        self.assertEqual(saved["archive_status"],"interrupted")
        self.assertEqual(saved["history"]["status"],"partial")
        self.assertEqual(saved["generations"][0]["start_s"],12)
        self.assertEqual(saved["utterances"],[])
        self.assertEqual(self.h.delete_sessions([sid])["deleted"],[sid])

    def test_matching_version_with_foreign_structure_is_refused_untouched(self):
        from engine.audio_translation.history.store import HistoryStore
        import hashlib
        directory=self.root/"foreign";directory.mkdir()
        database=directory/"history.sqlite3"
        with closing(sqlite3.connect(database)) as db:
            db.executescript("CREATE TABLE sessions(id TEXT,archive_status TEXT); PRAGMA user_version=1;")
        before=hashlib.sha256(database.read_bytes()).hexdigest()
        opened=None
        try:
            with self.assertRaises(self.Error) as error:opened=HistoryStore(directory)
            self.assertEqual(error.exception.code,"history_schema_unsupported")
            self.assertEqual(hashlib.sha256(database.read_bytes()).hexdigest(),before)
        finally:
            if opened:opened.close()

    def test_restart_reads_text_without_source_or_pipeline(self):
        view=self.begin()
        self.h.finish(view["session_id"],view,"closed")
        frozen=self.h.snapshot(view["session_id"])["profile_snapshot"]
        self.h.close()
        from engine.audio_translation.history.store import HistoryStore
        self.h=HistoryStore(self.root/"history",instance_id="second")
        self.addCleanup(self.h.close)
        listed=self.h.sessions()
        self.assertEqual(listed["items"][0]["session_id"],view["session_id"])
        result=self.h.snapshot(view["session_id"])
        self.assertTrue(result["read_only"])
        self.assertEqual(result["archive_status"],"closed")
        self.assertEqual(result["utterances"][0]["original_text"],"PRIVATE-SOURCE")
        self.assertEqual(result["profile_snapshot"],frozen)
        self.assertEqual(len(frozen["config_hash"]),64)

    def test_no_text_or_media_credentials_in_archive(self):
        view=self.begin(text=False)
        view["message"]="PRIVATE-ERROR"
        view["audio_url"]="/api/v1/sessions/x/audio/1?key=SECRET-MEDIA"
        view["utterances"][0].update(translation_ru="PRIVATE-TRANSLATION",
            translation_check=dict(status="corrected",reason="PRIVATE-REASON"),
            clips=[dict(url="SECRET-CLIP")])
        view["outputs"]={"mix":{"url":"SECRET-OUTPUT"}}
        view["recording"]={"save_text":True}
        self.h.record(view["session_id"],view,"stage.completed")
        result=self.h.snapshot(view["session_id"])
        self.assertIsNone(result["utterances"][0]["original_text"])
        self.assertEqual(result["outputs"],{})
        self.h.close()
        content=b"".join(p.read_bytes() for p in (self.root/"history").rglob("*") if p.is_file())
        for word in ("PRIVATE-SOURCE","PRIVATE-ERROR","PRIVATE-TRANSLATION","PRIVATE-REASON","SECRET-MEDIA","SECRET-CLIP","SECRET-OUTPUT","DO-NOT-STORE"):
            self.assertNotIn(word.encode(),content)

    def test_repeat_translation_preserves_versions_and_inherits_original_ids(self):
        view=self.begin();sid=view["session_id"]
        view["stage"]="translation";view["utterances"][0]["translation_ru"]="FIRST"
        self.h.record(sid,view,"stage.completed")
        first=self.h.snapshot(sid)["utterances"][0]["revision_id"]
        view["generation"]=2;view["utterances"][0]["translation_ru"]="SECOND"
        self.h.record(sid,view,"stage.completed",reason="translation_restarted")
        self.assertEqual(self.h.snapshot(sid,generation=1)["utterances"][0]["translation_ru"],"FIRST")
        row=self.h.snapshot(sid,generation=2)["utterances"][0]
        self.assertEqual(row["utterance_id"],"u1")
        self.assertEqual(row["origin_generation"],1)
        self.assertEqual(row["translation_ru"],"SECOND")
        old=self.h.utterance(sid,"u1",generation=1,revision_id=first)
        self.assertEqual(old["translation_ru"],"FIRST")
        self.assertGreaterEqual(len(self.h.utterance(sid,"u1",generation=2)["versions"]),2)
        with self.assertRaises(self.Error):
            self.h.utterance(sid,"u1",generation=2,revision_id=first)
        self.h.finish(sid,view,"closed")
        self.assertEqual(self.h.delete_sessions([sid])["deleted"],[sid])
        self.assertEqual(self.h.connection.execute("SELECT COUNT(*) FROM replica_revisions").fetchone()[0],0)

    def test_track_change_cannot_reuse_old_observation(self):
        view=self.begin();sid=view["session_id"]
        view["generation"]=2;view["audio_stream_index"]=3
        with self.assertRaises(self.Error):
            self.h.record(sid,view,"generation.started",reason="select_audio_stream")
        self.assertEqual(len(self.h.snapshot(sid)["generations"]),1)

    def test_cross_session_revision_is_not_readable(self):
        a=self.begin();b=self.begin("b"*32)
        foreign=self.h.snapshot(a["session_id"])["utterances"][0]["revision_id"]
        with self.assertRaises(self.Error) as error:
            self.h.utterance(b["session_id"],"u1",revision_id=foreign)
        self.assertEqual(error.exception.status,404)

    def test_unfinished_owner_is_interrupted_after_restart(self):
        view=self.begin();sid=view["session_id"]
        self.h.close()
        from engine.audio_translation.history.store import HistoryStore
        self.h=HistoryStore(self.root/"history",instance_id="second")
        self.addCleanup(self.h.close)
        result=self.h.snapshot(sid)
        self.assertEqual(result["archive_status"],"interrupted")
        self.assertEqual(result["history"]["status"],"partial")
        self.assertEqual(result["utterances"][0]["original_text"],"PRIVATE-SOURCE")

    def test_second_writer_is_refused_and_newer_schema_is_preserved(self):
        from engine.audio_translation.history.store import HistoryStore
        with self.assertRaises(self.Error):
            HistoryStore(self.root/"history",instance_id="second")
        self.begin()
        with self.assertRaises(self.Error):
            HistoryStore(self.root/"history",instance_id="third")
        self.h.close()
        path=self.root/"history"/"history.sqlite3"
        with closing(sqlite3.connect(path)) as c:c.execute("PRAGMA user_version=999")
        with self.assertRaises(self.Error) as error:HistoryStore(self.root/"history")
        self.assertEqual(error.exception.code,"history_schema_newer")
        with closing(sqlite3.connect(path)) as c:self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0],999)

    def test_list_pagination_and_filter_binding(self):
        self.begin("a"*32);self.begin("b"*32);self.begin("c"*32)
        first=self.h.sessions({"limit":1})
        second=self.h.sessions({"limit":1,"cursor":first["next_cursor"]})
        self.assertNotEqual(first["items"][0]["session_id"],second["items"][0]["session_id"])
        with self.assertRaises(self.Error):
            self.h.sessions({"limit":1,"cursor":first["next_cursor"],"client":"lab"})
        for filters in ({"limit":0},{"limit":101},{"cursor":"not-a-cursor"},{"surprise":1}):
            with self.assertRaises(self.Error):self.h.sessions(filters)

if __name__=="__main__":unittest.main()
