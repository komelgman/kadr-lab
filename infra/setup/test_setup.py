"""Black-box tests against the same executable as the interactive wizard."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.name == 'nt' and os.getenv('KADR_SETUP'), 'Set KADR_SETUP to the compiled EXE')
class Setup(unittest.TestCase):
    def setUp(self):
        self.exe = Path(os.environ['KADR_SETUP']).resolve()
        self.assertTrue(self.exe.is_file(), f'Missing Windows installer: {self.exe}')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.target = self.root / 'Кадр lab'
        self.log = self.root / 'setup.log'

    def install(self, components, success=True, *extra):
        mode=[] if '/PORTABLE=0' in extra else ['/PORTABLE=1']
        result = subprocess.run([self.exe, '/VERYSILENT', '/SUPPRESSMSGBOXES', '/SP-', '/NORESTART',
            *mode, f'/DIR={self.target}', f'/COMPONENTS={components}', f'/LOG={self.log}', *extra],
            cwd=self.root, timeout=180)
        self.assertEqual(result.returncode == 0, success, self.log.read_text('utf-8-sig', errors='replace')[-1700:])

    def test_player(self):
        self.install('lab')
        python = self.target / 'runtime/python.exe'
        subprocess.run([python, '-I', '-B', '-c',
                        'import sys, importlib.util; assert sys.version_info[:3] == (3,14,11); '
                        'assert importlib.util.find_spec("conda") is None'], check=True)
        self.assertNotIn('Kadr VC++', self.log.read_text('utf-8-sig', errors='replace'))
        self.assertTrue((self.target / 'engine-runtime.json').is_file())
        self.assertFalse((self.target / 'datasets').exists())
        self.assertFalse((self.target / 'ai').exists())
        self.assertTrue((self.target / 'bin/mpv.exe').is_file())
        stand = self.target / "infra/observability"
        for file in ["compose.yaml","provider.yaml","dashboards/overview.json","dashboards/playback.json",
                     "dashboards/traces.json","dashboards/detail.json"]:
            self.assertEqual((stand/file).read_bytes(),(Path(__file__).resolve().parent.parent/"observability"/file).read_bytes())
        self.assertIn("monitoring-start",(self.target/"lab/web/index.html").read_text("utf-8"))
        output = subprocess.check_output([self.target / 'runtime/python.exe','-I','-B','-X','utf8','-c',
            'import sys,json,lab.application;print(json.dumps([sys.executable,lab.application.__file__,*sys.path]))'],
            cwd=self.root, env=dict(os.environ,PYTHONPATH=str(self.root),PYTHONHOME=str(self.root)))
        for path in json.loads(output):
            self.assertTrue(Path(path).resolve().is_relative_to(self.target.resolve()), path)

    @unittest.skipUnless(os.getenv('KADR_ISCC'), 'Requires the Inno Setup compiler')
    def test_failed_runtime_check_rolls_back(self):
        import shutil
        from types import SimpleNamespace
        from unittest.mock import patch
        import build

        def broken_stage(folder):
            stage(folder)
            (folder / 'launch.py').write_text('raise SystemExit(1)', encoding='ascii')

        stage = build.stage
        args = SimpleNamespace(compiler=os.environ['KADR_ISCC'], out=self.root)
        with patch.object(build, 'stage', broken_stage):
            build.build(args, self.root / 'payload')
        packages = json.loads((build.HERE / 'package_sources.json').read_bytes())
        python = json.loads((build.HERE / 'runtime_sources.json').read_bytes())['python']['file']
        for name in [python, *(packages[k]['url'].split('/')[-1] for k in ('mpv', 'vulkan'))]:
            self.assertEqual(Path(name).name, name)
            if (self.exe.parent / name).is_file():
                shutil.copyfile(self.exe.parent / name, self.root / name)
        self.exe = self.root / 'KadrSetup.exe'
        self.install('lab', False)
        log = self.log.read_text('utf-8-sig', errors='replace')
        log = '\n'.join(line for line in log.splitlines() if 'Kadr setup:' in line)
        self.assertIn('Kadr setup: runtime check failed', log)
        self.assertIn('Kadr setup: abort before copying configuration', log)
        self.assertFalse((self.target / 'launch.py').exists())
        self.assertFalse((self.target / 'runtime/python.exe').exists())

    def test_datasets(self):
        self.install('dialogues,fleurs')
        self.assertNotIn('Kadr VC++', self.log.read_text('utf-8-sig', errors='replace'))
        for name in ('dialogues','fleurs'):
            self.assertTrue((self.target / f'datasets/{name}-v1/manifest.json').is_file())
        self.assertFalse((self.target / 'runtime').exists())

    @unittest.skipUnless(os.getenv('KADR_TEST_GPU_READY') == '1', 'Requires NVIDIA driver and VC++ x64')
    def test_engine_reuses_installed_runtime_before_extraction(self):
        import shutil
        self.exe = Path(shutil.copyfile(self.exe, self.root / 'KadrSetup.exe'))
        # Inno queues remote packages before extracting the first local archive.
        # Keep the engine preflight test offline even when Ollama is selected.
        setup = Path(__file__).resolve().parent
        runtime = json.loads((setup / 'runtime_sources.json').read_bytes())
        packages = json.loads((setup / 'package_sources.json').read_bytes())
        voices = json.loads((setup.parents[1] / 'assets/voices/release.json').read_bytes())
        for name in (runtime['python']['file'], 'VC_redist.x64.exe',
                     packages['ollama']['url'].rsplit('/', 1)[1], *(item['name'] for item in voices['files'])):
            self.assertRegex(name, r'\A[A-Za-z0-9][A-Za-z0-9_.-]*\Z')
            with (self.root / name).open('xb') as archive:
                archive.write(b'corrupt')
        self.install('engine', False)
        log = self.log.read_text('utf-8-sig', errors='replace')
        self.assertIn('Kadr VC++ x64: ready', log)
        self.assertNotIn('Kadr VC++ x64: install', log)
        self.assertIn(runtime['python']['file'], log)
        self.assertIn('Verification error: File hash is incorrect', log)
        self.assertFalse((self.target / 'ai/python.exe').exists())

    def test_local_proxy_exception(self):
        self.install('lab')
        subprocess.run([self.target/'runtime/python.exe','-I','-B','-c',
            'import launch,urllib.request; launch.environment(None,False); '
            'assert all(urllib.request.proxy_bypass(s) for s in ["127.0.0.1","localhost","example.org"])'],
            env=dict(os.environ,HTTP_PROXY='http://127.0.0.1:1',NO_PROXY='example.org'),check=True)

    def test_keep_wildcard_proxy(self):
        self.install('lab')
        subprocess.run([self.target/'runtime/python.exe','-I','-B','-c',
            'import launch,urllib.request; launch.environment(None,False); '
            'assert urllib.request.proxy_bypass("example.org")'],
            env=dict(os.environ,HTTP_PROXY='http://127.0.0.1:1',NO_PROXY='*'),check=True)

    def test_data_only_never_registers_app(self):
        self.install('fleurs',True,'/PORTABLE=0')
        self.assertTrue((self.target / 'datasets/fleurs-v1/manifest.json').is_file())
        self.assertFalse(list(self.target.glob('unins*.exe')))
        self.assertNotIn('Creating uninstall key',self.log.read_text('utf-8-sig', errors='replace'))

    def test_protect_existing(self):
        self.target.mkdir()
        marker = self.target / 'runtime'
        marker.write_text('keep')
        self.install('lab',False)
        self.assertEqual(marker.read_text(),'keep')

    def test_invalid(self):
        self.install('nonexistent',False)
        self.assertFalse((self.target/'runtime').exists())

    def test_reject_partial_choice(self):
        self.install('lab,nonexistent',False)
        self.assertFalse((self.target/'runtime').exists())

    def test_corrupt_archive(self):
        # A small copy of the EXE beside a defective package must fail offline.
        import shutil
        self.exe = Path(shutil.copyfile(self.exe,self.root/'KadrSetup.exe'))
        (self.root / 'kadr-fleurs-v1.zip').write_bytes(b'corrupt')
        self.install('fleurs',False)
        self.assertFalse((self.target/'datasets/fleurs-v1/manifest.json').exists())

    def test_no_network_consent(self):
        self.install('lab,torrserver',False)
        self.assertFalse((self.target/'bin/TorrServer-windows-amd64.exe').exists())


if __name__ == '__main__':
    unittest.main()
