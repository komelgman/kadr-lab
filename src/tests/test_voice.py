import hashlib,json
from pathlib import Path
import tempfile,unittest
from engine.media.synthesis.voice import voice_reference


class VoiceTests(unittest.TestCase):
    def test_missing_bank_identifies_the_runtime_setting(self):
        with self.assertRaisesRegex(ValueError, 'voice_bank') as error:
            voice_reference(None)
        self.assertNotIn('.ps1', str(error.exception).lower())

    def test_bank_hash_and_active_list_are_authoritative(self):
        with tempfile.TemporaryDirectory() as tmp:
            bank=Path(tmp); reference=bank/"reference.wav";reference.write_bytes(b"voice")
            item=dict(id="voxcpm-neutral",name="Synthetic",reference_file=reference.name,
                      reference_sha256=hashlib.sha256(reference.read_bytes()).hexdigest())
            manifest=dict(voices=[item],retired_voices=[dict(id="retired")])
            (bank/"voices.json").write_text(json.dumps(manifest))
            self.assertEqual(voice_reference(bank)["reference"],reference)
            with self.assertRaises(ValueError):voice_reference(bank,"retired")
            reference.write_bytes(b"changed")
            with self.assertRaises(ValueError):voice_reference(bank)

    def test_voice_fingerprint_is_frozen_for_the_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            bank=Path(tmp);reference=bank/"reference.wav";reference.write_bytes(b"voice")
            original=hashlib.sha256(reference.read_bytes()).hexdigest()
            reference.write_bytes(b"new voice")
            item=dict(id="voxcpm-neutral",name="Synthetic",reference_file=reference.name,
                      reference_sha256=hashlib.sha256(reference.read_bytes()).hexdigest())
            (bank/"voices.json").write_text(json.dumps(dict(voices=[item])))
            with self.assertRaises(ValueError):voice_reference(bank,expected_sha=original)

    def test_reference_cannot_escape_bank(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);bank=root/"bank";bank.mkdir();(root/"outside.wav").write_bytes(b"outside")
            item=dict(id="voxcpm-neutral",name="Synthetic",reference_file="../outside.wav",reference_sha256="x")
            (bank/"voices.json").write_text(json.dumps(dict(voices=[item])))
            with self.assertRaises(ValueError):voice_reference(bank)
