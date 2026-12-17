import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock
from lab.adapters.engine import EngineClient

class HistoryBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.client=EngineClient(Path(self.temp.name)/"engine",Path(self.temp.name))
        self.client.current="a"*32;self.client.source_id="live-video"
        self.client.ensure=Mock();self.client.request=Mock(return_value={"items":[]})

    def require(self,name):
        self.assertTrue(hasattr(self.client,name),name+" is not implemented")
        return getattr(self.client,name)

    def test_clear_all_pages_skips_live_and_experiment_runs(self):
        saved,linked,old="b"*32,"c"*32,"d"*32
        with self.client.experiments.db() as db:
            db.execute("INSERT INTO runs(id,sid) VALUES(?,?)",("test",linked))
        def row(sid,status="closed"):
            return dict(session_id=sid,archive_status=status)
        self.client.request.side_effect=[
            dict(items=[row(saved),row(linked),row(self.client.current,"active")],next_cursor="next"),
            dict(items=[row(old,"interrupted")],next_cursor=None),
            dict(deleted=[saved,old],cleanup_pending=1)]
        result=self.client.history_delete({"all_closed":True})
        self.assertEqual(result,dict(deleted=2,skipped=2,cleanup_pending=1))
        self.assertEqual(self.client.request.call_args.args,("POST","/api/v1/history/delete",dict(session_ids=[saved,old])))
        self.assertEqual(self.client.current,"a"*32)
        self.client.request.reset_mock()
        self.assertEqual(self.client.history_delete({"session_id":linked})["skipped"],1)
        for params in ({},{"all_closed":1},{"session_id":""},{"all_closed":True,"session_id":saved}):
            with self.assertRaises(ValueError):self.client.history_delete(params)
        self.client.request.assert_not_called()

    def test_history_reads_do_not_change_current_processing_owner(self):
        self.require("history_list")({"limit":20})
        self.require("history_session")("b"*32,generation=2)
        self.require("history_utterance")("b"*32,"u1",generation=2,revision_id="c"*32)
        self.assertEqual(self.client.current,"a"*32);self.assertEqual(self.client.source_id,"live-video")
        self.assertTrue(all(c.args[0]=="GET" for c in self.client.request.call_args_list))
        self.assertIn("generation=2",self.client.request.call_args.args[1])
        self.assertIn("revision_id=",self.client.request.call_args.args[1])

    def test_partial_clear_reports_confirmed_deletions_and_uncertain_batch(self):
        rows=[dict(session_id=f"{i:032x}",archive_status="closed") for i in range(101)]
        self.client.request.side_effect=[
            dict(items=rows[:100],next_cursor="next"),dict(items=rows[100:],next_cursor=None),
            dict(deleted=[r["session_id"] for r in rows[:100]],cleanup_pending=3),
            ValueError("Связь с движком потеряна.")]
        with self.assertRaisesRegex(ValueError,"Удалено сеансов: 100.*аудиофайлы: 3.*не подтверждён.*1.*Связь"):
            self.client.history_delete({"all_closed":True})
        self.assertEqual(self.client.request.call_count,4)

    def test_history_of_same_process_uses_archived_snapshot(self):
        self.client.request.side_effect=[dict(session_id="b"*32,generation=2,state="ready"),dict(historical=True,generation=2)]
        result=self.require("history_session")("b"*32)
        self.assertTrue(result["historical"])
        self.assertIn("generation=2",self.client.request.call_args.args[1])
        self.assertEqual(self.client.current,"a"*32)

    def test_bad_history_id_does_not_start_engine(self):
        method=self.require("history_session")
        with self.assertRaises(ValueError):method("../secrets")
        self.client.ensure.assert_not_called()

    def test_archive_card_requires_both_selectors_before_engine_start(self):
        for uid,generation in ((None,1),("u1",None)):
            with self.subTest(uid=uid,generation=generation):
                with self.assertRaises(ValueError):self.require("history_utterance")("b"*32,uid,generation=generation)
        self.client.ensure.assert_not_called()
        self.client.request.assert_not_called()

    def test_recording_selection_is_part_of_new_scene_request(self):
        self.client.request.return_value={"session_id":"b"*32}
        self.client.start("C:/scene.mp4",1,3,"video",recording={"save_text":True})
        payload=self.client.request.call_args.args[2]
        self.assertTrue(payload["recording"]["save_text"])

if __name__=="__main__":unittest.main()
