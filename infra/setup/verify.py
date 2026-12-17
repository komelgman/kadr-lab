"""Check a new portable installation from outside its own folder, without processing any media."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler, Request


def probe(root):
    python = root / 'runtime/python.exe'
    session = root / 'data/session.json'
    if session.exists():
        raise RuntimeError('Use a fresh test installation with no session')
    with tempfile.TemporaryDirectory() as temp:
        env = dict(os.environ, PYTHONPATH=temp, PYTHONHOME=temp, KADR_MODEL_ASSETS_ROOT=temp,
                   PATH=str(Path(os.environ['SystemRoot']) / 'System32'), LOCALAPPDATA=temp,
                   USERPROFILE=temp, HOME=temp, APPDATA=temp, OLLAMA_MODELS=temp,
                   HTTP_PROXY='http://127.0.0.1:1', NO_PROXY='')
        flags = dict(cwd=temp, env=env)
        lab = subprocess.Popen([python,'-I','-B',root/'launch.py','--no-browser'],**flags)
        try:
            for _ in range(200):
                if session.is_file() or lab.poll() is not None:
                    break
                time.sleep(.1)
            desc = json.loads(session.read_text(encoding='utf-8'))
            if desc['pid'] != lab.pid:
                raise RuntimeError('Session does not belong to test process')
            def post(action):
                req=Request(desc['url']+'/api/'+action,b'{}',
                            {'X-Kadr-Token':desc['token'],'Content-Type':'application/json'})
                with build_opener(ProxyHandler({})).open(req,timeout=10) as response:
                    return json.load(response)
            assert post('state')['app'] == 'kadr-lab'
            print('Kadr Lab API OK',python,flush=True)
            post('shutdown')
            assert lab.wait(timeout=20)==0
        finally:
            if lab.poll() is None:
                lab.terminate()
                lab.wait()
        subprocess.run([python,'-I','-B','-X','utf8','-c',CLIENT],check=True,timeout=120,**flags)
        if (root/'ai/python.exe').exists():
            subprocess.run([root/'ai/python.exe','-I','-B','-X','utf8','-c',GPU],check=True,timeout=180,**flags)


CLIENT = r"""
from pathlib import Path
import json, subprocess, sys, launch
from lab.adapters.engine import EngineClient
from lab.application import Application
root = launch.ROOT
cfg = json.loads(launch.CONFIG.read_text(encoding='utf8'))
assert all(Path(entry).resolve().is_relative_to(root) for entry in sys.path),sys.path
print('Lab imports',sys.path)
if (root/'bin/mpv.exe').exists():
    version=subprocess.check_output([root/'bin/mpv.exe','--no-config','--version'])
    print(root/'bin/mpv.exe',version.splitlines()[0])
if cfg['components']:
    assert not cfg['external_ollama'], 'Test requires the private Ollama option'
    launch.environment(Path(cfg['components']),False)
    client=EngineClient(root/'data/engine',root)
    try:
        client.ensure()
        assert client.request('GET','/api/v1/capabilities')['application']=='kadr-engine'
        assert client.child.pid==client.connection['pid']
        print('Engine API OK',client.child.args[0])
    finally:
        client.close()
"""

GPU = r"""
from pathlib import Path
import json, os, sys, ctypes, launch
root = launch.ROOT
cfg = json.loads(launch.CONFIG.read_text(encoding='utf8'))
models = Path(cfg['components'])
launch.environment(models,False)
from engine.media.backends.gpu_environment import configure_triton
assert Path(configure_triton()).resolve().is_relative_to(root)
from engine.media.backends.models import torch, FFMPEG, np, sf, WhisperModel, DemucsSession
import triton
print('Triton',triton.__file__)
from engine.audio_translation.translation.provider import Translator
import ctranslate2, langgraph, pydantic
assert all(Path(p).resolve().is_relative_to(root) for p in sys.path),sys.path
for path in [torch.__file__, ctranslate2.__file__, pydantic.__file__, sf.__file__, np.__file__, FFMPEG]:
    print(path)
    assert Path(path).resolve().is_relative_to(root)
assert torch.cuda.is_available()
print('GPU',torch.cuda.get_device_name(0))
print('CUDA matmul',torch.mm(torch.ones((2,2),device='cuda'),torch.ones((2,2),device='cuda')).cpu().tolist())
assert Path(cfg['ollama_dir']) == root/'private/Programs/Ollama'
assert Path(os.environ['KADR_OLLAMA_DIR']) == Path(cfg['ollama_dir'])
assert Path(os.environ['OLLAMA_MODELS']) == models/'ollama'
cuda = Path(cfg['ollama_dir'])/'lib/ollama/cuda_v12'
with os.add_dll_directory(str(cuda)):
    handles = [ctypes.WinDLL(str(cuda/name)) for name in ('cublasLt64_12.dll','cublas64_12.dll')]
    for dll in handles:
        buf=ctypes.create_unicode_buffer(32768)
        assert ctypes.windll.kernel32.GetModuleFileNameW(ctypes.c_void_p(dll._handle),buf,len(buf))
        print('Loaded',buf.value)
        assert Path(buf.value).resolve().is_relative_to(cuda)
server=Translator(root/'data',lambda:None)
try:
    assert Path(server.process.args[0]).resolve().is_relative_to(root)
    print('Local Ollama',server.process.args[0],os.environ['OLLAMA_MODELS'],server.model_id)
finally:
    server.close()
"""


if __name__ == '__main__':
    probe(Path(sys.argv[1]).resolve())
