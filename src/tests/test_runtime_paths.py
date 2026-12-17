"""Runtime selection across the lab, translation process and media worker, without GPU."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

from engine.audio_translation.translation import provider, service
from engine.pipeline import LocalPipeline
from lab.adapters.engine import EngineClient


class RuntimePathTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'Пример Кадр'
        self.models = self.root / 'models'
        self.models.mkdir(parents=True)
        self.config = self.root / 'engine-runtime.json'
        self.client = EngineClient(self.root / 'data', self.root)
        self.addCleanup(self.client.close)

    def configure(self, **extra):
        config = dict(python=sys.executable, components=str(self.models), **extra)
        self.config.write_text(json.dumps(config), encoding='utf-8')

    def test_pipeline_and_worker_share_installed_paths_and_overrides(self):
        expected = dict(asr='whisper-large-v3-turbo', demucs='demucs', zonos_root='ZONOS3-Mini',
                        zonos_runtime='zonos3_mini', source_analysis='streaming', diarization='nemotron')
        defaults = {k: str(self.models / v) for k, v in expected.items()}
        for override in ({}, {'diarization': str(self.root / 'other')},
                         {k: str(self.root / k) for k in defaults}):
            with self.subTest(override=override):
                pipeline = LocalPipeline(self.models, model_assets=override)
                self.assertEqual(pipeline.assets, defaults | override)
                self.assertEqual(pipeline.media.worker.config['model_assets'], defaults | override)

    def test_nemotron_uses_the_models_root_even_when_acoustic_assets_are_external(self):
        from engine.media.recognition.analysis import SourceAnalyzer
        pipeline = LocalPipeline(self.models, model_assets=dict(
            source_analysis=str(self.root / 'external' / 'audio'), diarization=None))
        self.assertEqual(Path(pipeline.assets['diarization']), self.models / 'nemotron')
        analyzer = SourceAnalyzer(self.models / 'streaming')
        self.assertEqual(Path(analyzer.diarization), self.models / 'nemotron')

    def test_no_config_means_no_runtime_even_if_sibling_files_exist(self):
        with patch.object(Path, 'is_file', lambda p: p != self.config), patch.object(Path, 'is_dir', return_value=True):
            with self.assertRaisesRegex(ValueError, 'engine-runtime.json'):
                self.client.configuration()

    def test_player_only_config_does_not_enable_inference(self):
        self.config.write_text(json.dumps(dict(python='', components='')), encoding='utf-8')
        with self.assertRaises(ValueError):
            self.client.configuration()

    def test_lab_uses_selected_assets_and_ollama_only_for_its_child(self):
        assets = {name: str(self.root / name) for name in LocalPipeline(self.models).assets}
        Path(assets['asr']).mkdir()
        selected = str(self.root / 'selected')
        self.configure(model_assets=assets, ollama_dir=selected)
        with patch.dict(os.environ, KADR_OLLAMA_DIR='other', OLLAMA_MODELS='other'), \
                patch('lab.adapters.engine.ProcessGroup'), \
                patch('lab.adapters.engine.subprocess.Popen', side_effect=OSError) as start:
            with self.assertRaises(OSError):
                self.client.ensure()
            command = start.call_args.args[0]
            self.assertEqual(json.loads(command[command.index('--model-assets-json') + 1]), assets)
            env = start.call_args.kwargs['env']
            self.assertEqual(env['KADR_OLLAMA_DIR'], selected)
            self.assertEqual(env['OLLAMA_MODELS'], str(self.models / 'ollama'))
            self.assertEqual(os.environ['OLLAMA_MODELS'], 'other')
        Path(assets['asr']).rmdir()
        (self.models / 'whisper-large-v3-turbo').mkdir()
        with self.assertRaises(ValueError):
            self.client.configuration()

    def test_translation_never_finds_desktop_installation_implicitly(self):
        exe = self.root / 'Programs/Ollama/ollama.exe'
        exe.parent.mkdir(parents=True)
        exe.touch()
        with patch.dict(os.environ, LOCALAPPDATA=str(self.root), OLLAMA_MODELS=str(self.models), KADR_OLLAMA_DIR=''), \
                patch.object(provider.subprocess, 'Popen', side_effect=AssertionError('unexpected launch')):
            with self.assertRaisesRegex(ValueError, 'KADR_OLLAMA_DIR'):
                provider.Translator(self.root, lambda: None)
            os.environ['KADR_OLLAMA_DIR'] = str(exe.parent)
            del os.environ['OLLAMA_MODELS']
            with self.assertRaisesRegex(ValueError, 'OLLAMA_MODELS'):
                provider.Translator(self.root, lambda: None)

    def test_media_worker_uses_the_selected_cuda_libraries_and_model_cache(self):
        from engine.media.backends.runtime import ModelRuntime
        from types import SimpleNamespace
        runtime = ModelRuntime(self.models)
        selected = self.root / 'selected'
        cuda = selected / 'lib/ollama/cuda_v12'
        dependencies = {name: MagicMock() for name in
                        ('torch', 'soundfile', 'faster_whisper', 'demucs_infer', 'imageio_ffmpeg', 'numpy')}
        dependencies['torch'].__file__ = str(self.root / 'torch/__init__.py')
        with patch.dict(sys.modules, dependencies), patch.dict(os.environ, KADR_OLLAMA_DIR=str(selected)), \
                patch.object(runtime, 'acquire_gpu'), patch('engine.media.backends.gpu_environment.configure_triton'), \
                patch('os.add_dll_directory', create=True) as add, patch('ctypes.WinDLL', create=True) as load:
            import importlib.util
            path = Path(__file__).resolve().parents[1] / 'engine/media/backends/models.py'
            spec = importlib.util.spec_from_file_location('engine.media.backends.models', path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            with patch.object(module, 'os', SimpleNamespace(name='nt', environ=os.environ, add_dll_directory=add)):
                runtime.ensure({'directory': self.root}, Mock(), lambda: None)
            self.assertEqual(Path(os.environ['HF_HOME']), self.models / 'cache/huggingface')
            add.assert_called_once_with(str(cuda))
            self.assertEqual([Path(call.args[0]).parent for call in load.call_args_list], [cuda, cuda])

    def test_standalone_pipeline_uses_own_models_unless_explicitly_overridden(self):
        (self.root / 'ollama.exe').touch()
        with patch.dict(os.environ, KADR_OLLAMA_DIR=str(self.root)), \
                patch.object(provider.subprocess, 'Popen') as start, \
                patch('urllib.request.urlopen') as read, patch.object(provider.Translator, 'preload'):
            read.return_value.__enter__.return_value.read.return_value = json.dumps(
                dict(models=[dict(name=provider.MODEL)]))
            for path in (None, str(self.root / 'explicit')):
                os.environ.pop('OLLAMA_MODELS', None)
                if path:
                    os.environ['OLLAMA_MODELS'] = path
                pipeline = LocalPipeline(self.models)
                start.return_value.poll.return_value = None
                service.prepare(pipeline, {'directory': self.root}, Mock(), lambda: None)
                start.return_value.poll.return_value = 0
                pipeline.engine.translator.close()
                self.assertEqual(start.call_args.kwargs['env']['OLLAMA_MODELS'], path or str(self.models / 'ollama'))
                self.assertEqual(os.environ.get('OLLAMA_MODELS'), path)

    def test_only_older_powershell_packages_keep_shared_data_directory(self):
        from lab import __main__ as lab
        receipt = self.root / 'installation.json'
        shared = self.root.parent / 'profile'
        with patch.dict(os.environ, LOCALAPPDATA=str(shared)):
            for metadata, expected in [
                (None, self.root / 'data'),
                (dict(layout='lab-package-v1'), shared / 'KadrLab/data'),
                (dict(layout='lab-package-v1', data_directory='data'), self.root / 'data'),
            ]:
                if metadata:
                    receipt.write_text(json.dumps(metadata), encoding='utf-8-sig')
                self.assertEqual(lab.default_data_directory(self.root), expected)
