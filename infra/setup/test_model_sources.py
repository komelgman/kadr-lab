"""Offline tests for the model layout shipped with the Windows installer."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urlparse
from zipfile import ZipFile

import model_sources as models


class ModelInstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.root = self.cache / "Чистая установка"
        self.urls = []
        self.spec = json.loads(Path(models.__file__).with_suffix(".json").read_bytes())

    def fetch(self, url, pin):
        self.assertRegex(pin, r"^[a-f0-9]{64}$")
        parts = urlparse(url)
        self.assertEqual(parts.scheme, "https")
        self.assertIn(parts.netloc, {"huggingface.co", "dl.fbaipublicfiles.com", "codeload.github.com"})
        self.assertNotIn(url, self.urls)
        self.urls.append(url)
        cached = self.cache / pin
        if parts.netloc == "codeload.github.com":
            prefix = self.spec["vendor"]["prefix"]
            with ZipFile(cached, "w") as z:
                z.writestr("unrelated.py", "never installed")
                z.writestr(prefix + "zonos3_mini_fast.py", "fast")
                z.writestr(prefix + "vendor/zonos3/utils/release.py", "release")
        elif "/manifests/" in url:
            cached.write_bytes(self.manifest)
            self.assertEqual(hashlib.sha256(self.manifest).hexdigest(), pin)
        else:
            cached.write_text(pin, encoding="ascii")
        return cached

    def test_installed_paths_follow_the_selected_model_disk_and_ollama_mode(self):
        import os,sys,build,launch
        from unittest.mock import patch
        app=self.cache/"Кадр программа"
        build.stage(app)
        models.install(self.root,self.fetch)
        for name in ('ai/python.exe','voices/voices.json'):
            path=app/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.touch()
        config=app/'engine-runtime.json'
        for external in (False,True):
            user=self.cache/'Профиль'
            directory=(user if external else app/'private')/'Programs/Ollama'
            with self.subTest(external=external),patch.object(launch,'ROOT',app),patch.object(launch,'CONFIG',config), \
                 patch.dict(os.environ,LOCALAPPDATA=str(user),KADR_OLLAMA_DIR='wrong',OLLAMA_MODELS='wrong'), \
                 patch.object(launch,'check_ollama') as check,patch.object(launch.subprocess,'run'), \
                 patch.object(sys,'path',[str(app),*sys.path]):
                launch.environment(self.root,external)
                self.assertEqual(Path(os.environ['KADR_OLLAMA_DIR']),directory)
                self.assertEqual(Path(os.environ['OLLAMA_MODELS']),self.root/'ollama')
                launch.check(self.root,external,False)
                check.assert_called_once_with(directory)
                cfg=json.loads(config.read_bytes())
                self.assertEqual(Path(cfg['python']),app/'ai/python.exe')
                self.assertEqual(Path(cfg['ollama_dir']),directory)
                self.assertEqual(Path(cfg['components']),self.root)
                self.assertEqual(set(cfg['model_assets']),{'asr','demucs','zonos_root','zonos_runtime','source_analysis','diarization'})
                for folder in cfg['model_assets'].values():
                    self.assertTrue(Path(folder).is_relative_to(self.root) and Path(folder).is_dir(),folder)
                from lab.adapters.engine import EngineClient
                actual=EngineClient(app/'data/engine',app).configuration()
                self.assertEqual(actual['model_assets'],cfg['model_assets'])

    def test_complete_offline_layout_and_ollama_identity(self):
        models.install(self.root, self.fetch)
        self.assertEqual(len(self.urls), 28)
        for name in ["ZONOS3-Mini/lm/zonos3_mini/model.pth",
                     "whisper-large-v3-turbo/model.bin",
                     "streaming/voice-grammar/model.safetensors",
                     "demucs/955717e8-8726e21a.th",
                     "nemotron/model.safetensors"]:
            self.assertTrue((self.root / name).is_file(), name)
        engine = self.root / "zonos3_mini"
        self.assertEqual((engine / "vendor/zonos3/utils/release.py").read_bytes(), b"release")
        self.assertFalse(list(self.root.rglob("unrelated.py")))
        target = self.root / "ollama/manifests/hf.co/Vikhrmodels/QVikhr-3-8B-Instruction-GGUF/Q8_0"
        self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(),
                         "3aa35749eeee2bc4757bd4bc213e0a5b124efac6af77f0e705d82d1db4113805")
        doc = json.loads(target.read_bytes())
        for layer in [doc["config"], *doc["layers"]]:
            self.assertTrue((self.root / "ollama/blobs" / layer["digest"].replace(":", "-")).is_file())

    def test_vendor_rejects_traversal(self):
        zpath = self.cache / "source"
        with ZipFile(zpath, "w") as z:
            z.writestr("engine/../escaped.py", "bad")
        with self.assertRaises(ValueError):
            models.extract_engine(zpath, "engine/", self.root)
        self.assertFalse((self.cache / "escaped.py").exists())

    def test_reject_unexpected_ollama_manifest(self):
        with self.assertRaises(ValueError):
            models.ollama_manifest(self.manifest.replace(b"1506", b"1507"), self.spec["ollama"])

    # Pinned public OCI response, including the original byte ordering.
    manifest = b'{"schemaVersion":2,"mediaType":"application/vnd.docker.distribution.manifest.v2+json","config":{"digest":"sha256:1b9ef0e89092815a12d8629d76283b667c7400a46501ab7b2ecc518bf19baa9f","mediaType":"application/vnd.docker.container.image.v1+json","size":552},"layers":[{"digest":"sha256:d8fcba702da618f70fadc85878d8d01dec0af542610c8154c9632662608542e4","mediaType":"application/vnd.ollama.image.model","size":8709518208},{"digest":"sha256:2d54db2b9bb29ce7db54fea63a891f5859603813c555b1f88b5e0994652897f9","mediaType":"application/vnd.ollama.image.template","size":1506},{"digest":"sha256:4a6ce91d86a89da52cb2e933cd34c731b4106ba641fd123f44e7e18e199e5ab8","mediaType":"application/vnd.ollama.image.params","size":99}]}'


if __name__ == "__main__":
    unittest.main()
