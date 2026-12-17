"""CPU-only checks for the installer's Windows runtime resolver."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

if __package__:
    from . import runtime_sources as runtime
else:
    import runtime_sources as runtime


class RuntimeSourcesTests(unittest.TestCase):
    def test_pinned_engine_and_separate_nemotron(self):
        lock = runtime.load_lock()
        self.assertEqual(lock['python']['file'], 'kadr-python-3.14.11-win-x64.zip')
        for name, version in {
            'torch': '2.11.0+cu130', 'langgraph': '1.3.0', 'pydantic': '2.13.2',
            'transformers': '5.5.4', 'faster-whisper': '1.2.1',
            'huggingface-hub': '1.11.0', 'tokenizers': '0.22.2', 'safetensors': '0.7.0',
            'triton-windows': '3.6.0.post25', 'ctranslate2': '4.9.1',
        }.items():
            self.assertIn('-' + version + '-', runtime.filename(lock['engine'][name]))
        nemotron = {
            'transformers': '5.27.1', 'huggingface-hub': '2.4.0',
            'tokenizers': '0.23.3', 'safetensors': '0.8.0',
            'click': '8.4.2', 'kernels': '0.19.1', 'tomlkit': '0.13.3',
        }
        self.assertEqual(lock['nemotron'].keys(), nemotron.keys())
        for name, version in nemotron.items():
            wheel = runtime.filename(lock['nemotron'][name])
            self.assertEqual(wheel.split('-', 2)[:2], [name.replace('-', '_'), version])
        for group in ('build', 'engine', 'nemotron'):
            for item in lock[group].values():
                self.assertRegex(item['sha256'], r'^[0-9a-f]{64}$')
                self.assertEqual(urlsplit(item['url']).scheme, 'https')
                self.assertIn(urlsplit(item['url']).hostname,
                              {'files.pythonhosted.org','download.pytorch.org','download-r2.pytorch.org'})
                self.assertNotRegex(runtime.filename(item), r'cp312-cp312|cp314t|manylinux')

    def test_wrong_package_origin_or_filename_is_rejected(self):
        for url in ('http://files.pythonhosted.org/f.whl','https://example.org/f.whl',
                    'https://files.pythonhosted.org/..%2Ff.whl'):
            with self.assertRaises(ValueError):
                runtime.filename({'url':url})

    def test_no_implicit_package_download_or_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / 'cached'
            artifact.write_bytes(b'wheel')
            digest = hashlib.sha256(b'wheel').hexdigest()
            packages = {'item': {'url':'https://files.pythonhosted.org/item-1-py3-none-any.whl',
                                 'sha256':digest}}
            captured = []
            def run(command, **kwargs):
                captured.append(command)
                manifest = Path(command[command.index('-r') + 1])
                self.assertIn('--hash=sha256:' + digest, manifest.read_text('utf8'))
                self.assertNotIn('https', manifest.read_text('utf8'))
            with patch.object(runtime.subprocess,'run',run):
                runtime.install_group(root/'python.exe', packages, root/'engine',
                                      lambda url, pin: artifact, root, {})
            for flag in ('--no-index','--no-deps','--no-build-isolation','--require-hashes'):
                self.assertIn(flag, captured[0])

    def test_repository_selected_by_installer(self):
        with tempfile.TemporaryDirectory() as tmp:
            seen = []
            def stop(url, digest):
                seen.append(url)
                raise TimeoutError
            root = Path(tmp)
            for repo in ('owner/first','owner/two'):
                with self.assertRaises(TimeoutError):
                    runtime.install(root, root/'models', root/'cache', repo, stop)
                self.assertTrue(seen[-1].startswith(f'https://github.com/{repo}/releases/download/'))
            self.assertFalse((root/'ai/python.exe').exists())

    def test_bootstrap_reuses_only_verified_installer_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bootstrap = root / 'runtime'
            bootstrap.mkdir()
            (bootstrap / 'python.exe').write_bytes(b'from installer')
            (bootstrap / 'python314._pth').write_text('lab-only')
            def check_builder(*args, **kwargs):
                self.assertEqual((root/'ai/python.exe').read_bytes(), b'from installer')
                self.assertFalse((root/'ai/python314._pth').exists())
                self.assertEqual((bootstrap/'python314._pth').read_text(), 'lab-only')
                raise TimeoutError
            with patch.object(runtime.subprocess,'run',check_builder), self.assertRaises(TimeoutError):
                runtime.install(root, root/'models', root/'cache', 'owner/project', self.fail,
                                bootstrap=bootstrap)

    @unittest.skipUnless(os.environ.get('KADR_RUNTIME_CACHE'), 'Requires the verified release cache')
    def test_release_installs_offline_and_imports_without_user_python(self):
        """Set KADR_RUNTIME_CACHE to a directory of files named by SHA-256."""
        cache = Path(os.environ['KADR_RUNTIME_CACHE']).resolve()
        def offline(url, sha256):
            artifact = cache / sha256
            with artifact.open('rb') as stream:
                self.assertEqual(hashlib.file_digest(stream, 'sha256').hexdigest(), sha256, url)
            return artifact
        with tempfile.TemporaryDirectory(prefix='Кадр ') as tmp:
            app = Path(tmp)
            runtime.install(app, app/'models', cache, 'test/repository', offline)
            env = dict(os.environ, CUDA_VISIBLE_DEVICES='', HF_HUB_OFFLINE='1',
                       PATH=str(Path(os.environ['SystemRoot'])/'System32'),
                       PYTHONHOME='invalid', PYTHONPATH='invalid')
            for check in (ENGINE_CHECK, DIARIZATION_CHECK):
                subprocess.run([app/'ai/python.exe', '-I', '-B', '-c', check],
                               env=env, cwd=app, check=True, timeout=240)


ENGINE_CHECK = """
from pathlib import Path
import sys
import torch, triton, torchaudio, torchvision, av, onnxruntime, soundfile
import faster_whisper, demucs_infer, pydantic, langgraph, transformers
from transformers import Wav2Vec2FeatureExtractor, Wav2Vec2Model
from dac.nn.quantize import ResidualVectorQuantize
assert torch.__version__ == '2.11.0+cu130'
assert transformers.__version__ == '5.5.4'
assert all(Path(p).is_relative_to(Path.cwd()) for p in sys.path)
"""

DIARIZATION_CHECK = """
from pathlib import Path
import sys
packages = Path.cwd() / 'models/nemotron/packages'
sys.path.insert(0, str(packages))
import transformers, tokenizers, safetensors, huggingface_hub, click, kernels, tomlkit
from transformers import AutoProcessor, AutoModelForAudioFrameClassification
assert transformers.__version__ == '5.27.1'
for module in transformers, tokenizers, safetensors, huggingface_hub, click, kernels, tomlkit:
    assert Path(module.__file__).is_relative_to(packages)
"""


if __name__ == '__main__':
    unittest.main()
