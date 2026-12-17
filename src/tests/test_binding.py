import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from lab.application import Application


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.source=self.root/"video.mp4";self.source.write_bytes(b"video-one")
        self.app=Application(self.root/"data")
        self.app.start("local",str(self.source),target="browser",owner="first")
        self.job=self.app.job["view"]["id"]

    def tearDown(self):
        self.app.stop();self.app.engine.close();self.temp.cleanup()

    def test_changed_open_file_cannot_start_asr(self):
        self.source.write_bytes(b"different-video")
        with patch.object(self.app.engine,"start",return_value={}) as start:
            with self.assertRaises(ValueError):
                self.app.dispatch("processing/start",dict(job=self.job,owner="first",from_s=0,to_s=1))
            start.assert_not_called()

    def test_original_signature_is_forwarded_to_engine(self):
        with patch.object(self.app.engine,"start",return_value={}) as start:
            self.app.dispatch("processing/start",dict(job=self.job,owner="first",from_s=0,to_s=1))
            self.assertEqual(start.call_args.kwargs.get("expected_signature"),list(self.app.job["file_signature"]))

    def test_second_tab_cannot_cancel_owner_processing(self):
        with patch.object(self.app.engine,"cancel") as cancel:
            with self.assertRaises(ValueError):
                self.app.dispatch("processing/cancel",dict(job=self.job,owner="second"))
            cancel.assert_not_called()
