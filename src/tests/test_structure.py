"""Check application structure, imports and source isolation."""
import ast,importlib,unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

class StructureTests(unittest.TestCase):
    def test_installed_scenarios_respect_the_selected_application_folder(self):
        import os,shutil,subprocess
        for p in ROOT.joinpath('tests').glob('*.cjs'):
            with self.subTest(file=p.name):
                self.assertNotIn('KadrLab',p.read_text(encoding='utf-8'))
        if shutil.which('node'):
            profile=ROOT/'Local AppData'
            selected=ROOT/'Приложения'/'Кадр'
            for override,expected in [('',profile/'Kadr'),(str(selected),selected)]:
                env=dict(os.environ,KADR_LAB_INSTALL=override,LOCALAPPDATA=str(profile))
                result=subprocess.check_output(['node','-e',"console.log(require('./installation.cjs'))"],
                    cwd=ROOT/'tests',env=env,encoding='utf-8')
                self.assertEqual(Path(result.strip()),expected)

    def test_source_acceptance_child_uses_the_selected_tree_in_isolated_mode(self):
        import subprocess,sys,tempfile
        source=ast.parse((ROOT/'tests/extraction_real.py').read_text(encoding='utf-8'))
        code=next(node.value.value for node in source.body if isinstance(node,ast.Assign)
                  and getattr(node.targets[0],'id',None)=='code')
        bootstrap=code.split('from engine.audio_translation.sessions import',1)[0]
        probe="""
import engine
assert Path(engine.__file__).resolve().parent==Path.cwd()/'engine',engine.__file__
try:import dubbing_legacy
except ModuleNotFoundError:pass
"""
        with tempfile.TemporaryDirectory() as folder:
            marker=Path(folder)/'legacy.txt'
            result=subprocess.run([sys.executable,'-I','-B','-c',bootstrap+probe,str(marker)],
                                  cwd=ROOT,capture_output=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(marker.read_text(encoding='utf-8'),'dubbing_legacy')

    def test_workers_and_shared_modules_do_not_depend_on_session_controller(self):
        violations=[]
        for group in ('media','context','shared','audio_translation'):
            for file in (ROOT/'engine'/group).rglob('*.py'):
                for node in ast.walk(ast.parse(file.read_text(encoding='utf-8-sig'))):
                    names=[node.module or ''] if isinstance(node,ast.ImportFrom) else [i.name for i in node.names] if isinstance(node,ast.Import) else []
                    for name in names:
                        if group=='audio_translation':
                            forbidden=('engine.media.backends.models','torch','faster_whisper','demucs_infer')
                        else:
                            forbidden=('engine.audio_translation','engine.pipeline','engine.server','lab')
                            if group=='shared':forbidden+=('engine.media','engine.context')
                        if name.startswith(forbidden):violations.append((file.name,node.lineno,name))
        self.assertEqual([],violations)

    def test_vertical_slice_modules_are_importable_without_models(self):
        for name in ['media.recognition.service','audio_translation.translation.service',
                     'media.synthesis.service','media.mixing.service','audio_translation.playback.sessions',
                     'audio_translation.history.store','context.service','context.client','shared.process']:
            with self.subTest(name=name):importlib.import_module('engine.'+name)
    def test_legacy_python_modules_are_not_imported_by_application(self):
        forbidden={'benchmark','actor_style','voice_features','profiled'};found=[]
        for file in (ROOT/'engine').rglob('*.py'):
            for node in ast.walk(ast.parse(file.read_text(encoding='utf-8-sig'))):
                names=[node.module or ''] if isinstance(node,ast.ImportFrom) else [i.name for i in node.names] if isinstance(node,ast.Import) else []
                for name in names:
                    first=name.split('.')[0]
                    if first.startswith('dubbing_') or first in forbidden:found.append(file.relative_to(ROOT).as_posix()+':'+str(node.lineno)+':'+name)
        self.assertEqual(found,[], 'Application must run with old Kadr Python imports blocked')
    def test_runtime_does_not_register_legacy_source_paths(self):
        found=[]
        for file in (ROOT/'engine').rglob('*.py'):
            content=file.read_text(encoding='utf-8-sig')
            if 'num-desktop' in content or 'dubbing-dialogue' in content:found.append(file.relative_to(ROOT).as_posix())
        self.assertEqual(found,[], 'Only explicit model assets may be outside src')

    def test_engine_configuration_uses_assets_not_legacy_code(self):
        import json,tempfile,sys
        from lab.adapters.engine import EngineClient
        with tempfile.TemporaryDirectory() as name:
            root=Path(name);assets=root/'assets';(assets/'whisper-large-v3-turbo').mkdir(parents=True)
            expected=dict(components=str(assets),python=sys.executable)
            (root/'engine-runtime.json').write_text(json.dumps(expected),encoding='utf-8')
            client=EngineClient(root/'data',root)
            self.assertEqual(client.configuration(),dict(expected,allowed_subtitle_catalogs=[]))

    def test_owned_zonos_timing_preserves_result_and_measures_elapsed(self):
        import sys,types,importlib.util
        from unittest.mock import patch
        torch=types.SimpleNamespace(cuda=types.SimpleNamespace(synchronize=lambda:None))
        with patch.dict(sys.modules,{'torch':torch,'numpy':types.ModuleType('numpy'),'soundfile':types.ModuleType('soundfile')}):
            spec=importlib.util.spec_from_file_location('_owned_zonos_test',ROOT/'engine/media/backends/zonos.py')
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            value,seconds=module.timed(lambda:'computed')
        self.assertEqual(value,'computed');self.assertGreaterEqual(seconds,0)

class ThinLabTests(unittest.TestCase):
    def test_history_requests_topology_from_http_adapter(self):
        from lab.features.history.commands import dispatch
        from types import SimpleNamespace
        payload={'react_v5':{'nodes':[]}}
        client=SimpleNamespace(workflows=lambda:payload)
        self.assertIs(dispatch(client,'workflows',{}),payload)

    def test_lab_boots_without_inference_or_control_site_packages(self):
        import subprocess,sys
        result=subprocess.run([sys.executable,'-I','-S','-B','-X','utf8','-c',"import sys;sys.path.insert(0,sys.argv[1]);import lab.application,lab.adapters.engine;print('thin-lab-ok')",str(ROOT)],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr);self.assertIn('thin-lab-ok',result.stdout)
