"""Offline checks for the lab's audio window, without launching a media service."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lab.application import Application
from lab.features.experiments.feed import Feed, RATE
from lab.features.experiments.registry import Registry
from lab.features.settings.store import Settings


class LookaheadTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app=Application(self.root,root=self.root)

    def test_default_old_config_and_strict_numeric_validation(self):
        self.app.settings.path.write_text('{"username":"existing"}',encoding="utf-8")
        self.assertEqual(self.app.dispatch("settings",{})["lookahead_s"],10)
        for seconds in (0,2.5):
            self.app.dispatch("settings/save",{"lookahead_s":seconds})
            self.assertEqual(Settings(self.app.settings.path,"mpv.exe").read()["lookahead_s"],seconds)
        for bad in (False,None,"3",-1,float("nan"),float("inf"),10**500):
            with self.assertRaises(ValueError):
                self.app.dispatch("settings/save",{"lookahead_s":bad})
        saved=self.app.dispatch("settings/save",{"torrserver_url":""})
        self.assertEqual((saved["username"],saved["lookahead_s"]),("existing",2.5))

    def test_saved_window_controls_pcm_and_is_frozen_per_experiment(self):
        client=SimpleNamespace(directory=self.root/"engine",lock=threading.RLock(),current=None,
                               request=Mock(return_value=dict(session_id="a"*32,state="processing")))
        registry=Registry(client)
        self.app.engine=SimpleNamespace(experiment_create=registry.create)
        source=dict(kind="file",path=str(self.root/"scene.mp4"),sha256="test",signature=[1])
        conditions=dict(source=dict(kind="file",path=source["path"]),range=dict(from_s=15,to_s=45),experiment={},profile={})
        def create(key):
            return self.app.dispatch("experiments/create",dict(conditions=conditions,idempotency_key=key))
        with patch("lab.features.experiments.registry.service.source_snapshot",return_value=source), \
                patch.object(registry,"resolve",return_value={"configuration":{}}):
            self.app.dispatch("settings/save",{"lookahead_s":2.5})
            first=create("first")
            self.app.dispatch("settings/save",{"lookahead_s":0})
            self.assertEqual(create("second")["conditions"]["experiment"]["lookahead_s"],0)
            self.assertEqual(conditions["experiment"],{})
            feed=object.__new__(Feed)
            feed.changed=threading.Condition()
            feed.last=45*RATE
            feed.track=1
            feed.descriptor=lambda:dict(kind="pcm_stream")
            with patch("lab.features.experiments.registry.Feed",return_value=feed):
                registry.start(first["experiment_id"],"-")
            self.assertEqual(feed.limit,17.5*RATE)
            payload=client.request.call_args.args[2]
            self.assertNotIn("experiment",payload)
            self.assertNotIn("lookahead_s",payload)
            self.assertEqual(payload["source"]["kind"],"pcm_stream")
            conditions["experiment"]={"lookahead_s":6}
            self.assertEqual(create("legacy")["conditions"]["experiment"]["lookahead_s"],6)
