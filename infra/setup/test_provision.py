"""Installation contract without local binaries, model weights or Git credentials."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import build


class SetupSources(unittest.TestCase):
    def test_default_build_offers_all_components(self):
        import runpy
        import sys

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)

            def compile_wizard(command, check):
                stage = Path(next(arg.removeprefix("/DStage=") for arg in command if str(arg).startswith("/DStage=")))
                self.assertTrue((stage / "provision.py").is_file())
                packages = (stage.parent / "packages.iss").read_text(encoding="utf-8-sig")
                wizard = Path(command[-1]).read_text(encoding="utf-8-sig")
                for component in ("engine", "lab", "dialogues", "fleurs", "torrserver"):
                    self.assertIn(f"Name: {component};", wizard)
                    self.assertIn(f"Components: {component};", packages)
                (out / "KadrSetup.exe").touch()

            with (
                mock.patch.object(sys, "argv", ["build.py", "--out", tmp]),
                mock.patch("subprocess.run", side_effect=compile_wizard) as compiler,
                mock.patch("sys.stdout", new_callable=io.StringIO),
            ):
                runpy.run_path(str(build.HERE / "build.py"), run_name="__main__")
                compiler.assert_called_once()

    def test_packages_follow_repository_without_source_scripts_or_binary_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp) / "assets"
            assets.mkdir()
            (assets / "repository.txt").write_text("changed/owner-repo", encoding="ascii")
            for group in ("test-set", "voices"):
                (assets / group).mkdir()
                (assets / group / "release.json").write_bytes((build.ASSETS / group / "release.json").read_bytes())
            with mock.patch.object(build, "ASSETS", assets), mock.patch.object(build, "SRC", Path(tmp) / "src"):
                entries = build.packages()
                self.assertIn("https://github.com/changed/owner-repo/releases/download/test-sets-v1/", entries)
                self.assertIn("changed/owner-repo/releases/download/voices-v1.0.0/", entries)
                self.assertIn("https://github.com/changed/owner-repo/releases/download/python-v3.0.0/kadr-python-3.14.11-win-x64.zip", entries)
                self.assertIn("bd9904b2370fe19fad5314864d1318448698dfb56b0ffec91f1b8e4875f015a2", entries)
                self.assertNotIn("embeddable", entries)
                self.assertIn("https://github.com/shinchiro/mpv-winbuild-cmake/", entries)
                self.assertIn("https://github.com/YouROK/TorrServer/releases/download/MatriX.152/", entries)
                self.assertIn("https://github.com/ollama/ollama/releases/download/", entries)
                for line in entries.splitlines():
                    if "download" in line:
                        self.assertRegex(line, 'Hash: "[0-9a-f]{64}"')
                self.assertIn("https://sdk.lunarg.com/sdk/download/", entries)
                self.assertIn("Check: NeedsVulkan and not ", entries)
                self.assertEqual(len(entries.splitlines()), 18)
                (assets / "repository.txt").write_text("bad/repo?url=evil", encoding="ascii")
                with self.assertRaises(ValueError):
                    build.packages()

    def test_clean_python_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build.stage(root)
            self.assertEqual((root / 'runtime/python314._pth').read_text().splitlines(), ['.', 'Lib', 'DLLs', '..'])
            for file in ['model_sources.py', 'runtime_sources.py', 'model_sources.json',
                         'runtime_sources.json', 'repository.txt', 'provision.py']:
                self.assertTrue((root / file).is_file(), file)

    def test_wizard_never_demands_a_stand_snapshot(self):
        text = (build.HERE / "KadrSetup.iss").read_text(encoding="utf-8-sig")
        for old in ("models.zip", "ollama.zip", "ai.zip"):
            self.assertNotIn(old, text)
        self.assertIn("provision", text)

    def test_package_hashes_cover_both_local_and_remote_sources(self):
        entries = build.packages()
        manifest = json.loads((build.HERE / "package_sources.json").read_bytes())
        for name in ("mpv", "vulkan", "torrserver", "ollama"):
            package = manifest[name]
            self.assertIn(package["url"], entries)
            self.assertEqual(entries.count(package["sha256"]), 2)
        for group in ("test-set", "voices"):
            release = json.loads((build.ASSETS / group / "release.json").read_bytes())
            for item in release["files"]:
                self.assertIn(f'/{release["tag"]}/{item["name"]}', entries)
                self.assertEqual(entries.count(item["sha256"]), 2)

    def test_bad_install_source_is_rejected_before_compilation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = json.loads((build.HERE / "package_sources.json").read_bytes())
            (root / "runtime_sources.json").write_bytes((build.HERE / "runtime_sources.json").read_bytes())
            for key, value in (("url", "http://example.org/app.exe"),
                               ("url", "https://github.com/vendor/app/releases/download/v1/renamed.exe"),
                               ("url", "https://github.com/vendor/app/releases/download/v1/../app.exe"),
                               ("sha256", "bad"), ("external_size", 0)):
                invalid = dict(manifest, torrserver=dict(manifest["torrserver"], **{key: value}))
                (root / "package_sources.json").write_text(json.dumps(invalid), encoding="utf-8")
                with self.subTest(key=key, value=value), mock.patch.object(build, "HERE", root):
                    with self.assertRaises(ValueError):
                        build.packages()

    def test_wizard_checks_the_same_files_as_the_downloader(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp) / "assets"
            (assets / "voices").mkdir(parents=True)
            (assets / "voices/release.json").write_bytes((build.ASSETS / "voices/release.json").read_bytes())
            (assets / "test-set").mkdir()
            (assets / "repository.txt").write_text("changed/repo", encoding="ascii")
            release = json.loads((build.ASSETS / "test-set/release.json").read_bytes())
            for item in release["files"]:
                item["name"] = item["name"].replace(".zip", "-new.zip")
            (assets / "test-set/release.json").write_text(json.dumps(release), encoding="utf-8")
            with mock.patch.object(build, "ASSETS", assets):
                entries = build.packages(include_defines=True)
            wizard = (build.HERE / "KadrSetup.iss").read_text(encoding="utf-8-sig")
            for key, name in (("Dialogues", "kadr-dialogues-v1-new.zip"),
                              ("Fleurs", "kadr-fleurs-v1-new.zip"),
                              ("Torrserver", "TorrServer-windows-amd64.exe")):
                self.assertIn(f'#define {key}File "{name}"', entries)
                self.assertIn(f'Source: "{{src}}\\{name}"', entries)
                self.assertIn(f"FileExists(ExpandConstant('{{src}}\\{{#{key}File}}'))", wizard)

    def test_gpu_without_bf16_cannot_pass_engine_preflight(self):
        import launch
        cuda = mock.Mock()
        cuda.is_available.return_value = True
        cuda.is_bf16_supported.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'BF16'):
            launch.check_cuda(cuda)
        cuda.is_bf16_supported.return_value = True
        launch.check_cuda(cuda)
        cuda.is_available.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'CUDA'):
            launch.check_cuda(cuda)

    def test_both_ollama_cuda_libraries_are_required(self):
        import launch
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory/'ollama.exe').touch()
            libraries = directory/'lib/ollama/cuda_v12'
            libraries.mkdir(parents=True)
            (libraries/'cublas64_12.dll').touch()
            with self.assertRaisesRegex(FileNotFoundError, 'cublasLt64_12.dll'):
                launch.check_ollama(directory)
            (libraries/'cublasLt64_12.dll').touch()
            with self.assertRaisesRegex(ValueError, 'Ollama'):
                launch.check_ollama(directory)

    def test_cache_and_temp_follow_storage_disk(self):
        import provision
        app = Path("C:/app")
        default = provision.cache_path(app, app / "models")
        self.assertEqual(default, Path("C:/app.kadr-cache"))
        separate = provision.cache_path(app, Path("D:/storage/weights"))
        self.assertEqual(separate, Path("D:/storage/weights.kadr-cache"))
        with self.assertRaises(ValueError):
            provision.cache_path(app, app / 'ai')
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with mock.patch.object(provision.shutil, 'disk_usage') as space:
                space.return_value.free = 10 * 1024 ** 3
                with self.assertRaisesRegex(OSError, "ГиБ"):
                    provision.check_space(base, base, base)
                space.return_value.free = 80 * 1024 ** 3
                provision.check_space(base, base, base)

    def test_engine_checks_use_new_root_and_rollback_on_failure(self):
        import provision
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            app, models = base/'app', base/'models'
            app.mkdir()
            probe = base/'probe'
            probe.write_bytes(b'probe')
            def models_install(stage, fetch):
                (stage/'nemotron').mkdir()
            def runtime_install(root, data, cache, repository, fetch, *, bootstrap):
                self.assertEqual(bootstrap, app/'runtime')
                self.assertEqual((data/'nemotron/layer16-gpu.npz').read_bytes(), b'probe')
                (root/'ai').mkdir()
            with mock.patch('model_sources.install', side_effect=models_install), \
                 mock.patch('runtime_sources.install', side_effect=runtime_install), \
                 mock.patch('provision.Cache.__call__', return_value=probe) as fetch, \
                 mock.patch('provision.subprocess.run', side_effect=RuntimeError('check')) as check:
                with self.assertRaisesRegex(RuntimeError, 'check'):
                    provision.install(app, models, base/'cache', 'example/repo', ['--external'])
                self.assertIn('example/repo/releases/download/voice-probe-v1.0.0/', fetch.call_args.args[0])
                self.assertIn('--external', check.call_args.args[0])
                self.assertFalse(models.exists())
                self.assertFalse((app/'ai').exists())
                models.mkdir()
                (models/'existing').write_text('keep')
                with self.assertRaises(FileExistsError):
                    provision.install(app, models, base/'cache', 'example/repo', [])
                self.assertTrue((models/'existing').exists())

    def test_resume_verify_and_reuse(self):
        from provision import Cache
        with tempfile.TemporaryDirectory() as tmp:
            cache = Cache(Path(tmp))
            sha = hashlib.sha256(b"abcdef").hexdigest()
            (Path(tmp) / (sha + ".part")).write_bytes(b"abc")
            reply = io.BytesIO(b"def")
            reply.status = 206
            reply.headers = {"Content-Range": "bytes 3-5/6", "Content-Length":"3"}
            with mock.patch.object(cache, "open", return_value=reply) as receive:
                path = cache("https://example.org/file", sha)
                self.assertEqual(receive.call_args.args[0].get_header("Range"), "bytes=3-")
                self.assertEqual(path.read_bytes(), b"abcdef")
                self.assertEqual(cache("https://example.org/file", sha), path)
                self.assertEqual(receive.call_count, 1)

    def test_reject_insecure_and_corrupt_download(self):
        from provision import Cache
        with tempfile.TemporaryDirectory() as tmp:
            cache = Cache(Path(tmp))
            sha = "0" * 64
            reply = io.BytesIO(b"bad")
            reply.status = 200
            reply.headers = {}
            with mock.patch.object(cache, "open", return_value=reply) as receive:
                with self.assertRaises(ValueError):
                    cache("http://example.org/file", sha)
                receive.assert_not_called()
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    cache("https://example.org/file", sha)
            self.assertFalse((Path(tmp) / sha).exists())
            self.assertFalse((Path(tmp) / (sha + ".part")).exists())


if __name__ == "__main__":
    unittest.main()
