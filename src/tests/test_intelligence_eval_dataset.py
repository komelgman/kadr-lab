"""Only demonstration media enter the player. The scoring reference stays offline."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.test_evaluation import ReleaseFixture, digest


class DatasetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.fixture = ReleaseFixture(self.root)

    def test_playback_uses_the_checked_preview_and_track(self):
        from evals.media import playback_variant
        item = playback_variant(self.root, 'clip')
        self.assertEqual(item['kind'], 'preview')
        self.assertEqual(item['audio_stream_index'], 1)
        self.assertEqual(item['duration_s'], 14)
        self.assertEqual(Path(item['path']).read_bytes(), self.fixture.preview)
        with self.assertRaisesRegex(ValueError, 'Unknown clip'):
            playback_variant(self.root, 'other')
        Path(item['path']).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            playback_variant(self.root, 'clip')

    def test_garden_check_rejects_another_valid_release(self):
        from evals.dataset import check_garden
        with self.assertRaisesRegex(ValueError, 'Garden EN'):
            check_garden(self.root)

    def test_release_check_covers_files_outside_the_playback_path(self):
        from evals.dataset import check_garden
        manifest = digest((self.root / 'manifest.json').read_bytes())
        with patch('evals.dataset.MANIFEST_SHA256', manifest):
            report = check_garden(self.root)
            self.assertEqual(report['clips'], ['clip'])
            self.assertEqual(report['references'], len(self.fixture.rows))
            (self.root / 'dataset/comparison.jsonl').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                check_garden(self.root)

    def test_installed_playback_requires_an_explicit_release(self):
        from tests.torrserver_acceptance import verify
        with self.assertRaisesRegex(ValueError, '--dataset'):
            verify('mpv', installed=self.root)

    def test_catalogue_uses_public_issue_links_only(self):
        from evals.suites import cases
        for case in cases():
            for key, value in case.reference_context.items():
                if key.endswith('issue_ref'):
                    self.assertTrue(value.startswith('docs/'), case.id)
