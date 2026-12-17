"""Private process environment for an installed Kadr instance."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / 'engine-runtime.json'


def environment(models, external):
    # Isolate even when invoked from an activated environment or a developer shell.
    for key in list(os.environ):
        if key.startswith(('PYTHON', 'OLLAMA_', 'CUDA_PATH', 'CONDA_', 'HF_')) or key in {
                'CUDA_HOME','VIRTUAL_ENV','IMAGEIO_FFMPEG_EXE','TORCH_HOME','TRITON_CACHE_DIR',
                'KADR_MODEL_ASSETS_ROOT','KADR_OLLAMA_DIR'}:
            del os.environ[key]
    bypass = os.environ.get('NO_PROXY', '').strip(',')
    if bypass != '*':
        os.environ['NO_PROXY'] = ','.join(filter(None, [bypass, '127.0.0.1', 'localhost']))
    windows = Path(os.environ['SystemRoot'])
    os.environ.update(PATH=os.pathsep.join(map(str,[ROOT/'bin',windows/'System32',windows])),
                      PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1')
    if not external:
        os.environ['LOCALAPPDATA'] = str(ROOT/'private')
        if models:
            # Keep new Ollama profile files out of the interactive user's home.
            os.environ.update(USERPROFILE=str(ROOT/'private'), HOME=str(ROOT/'private'))
    if models:
        cache = models/'cache'
        cache.mkdir(exist_ok=True)
        os.environ.update(KADR_OLLAMA_DIR=str(Path(os.environ['LOCALAPPDATA'])/'Programs/Ollama'),
                          OLLAMA_MODELS=str(models/'ollama'),TEMP=str(cache),TMP=str(cache),
                          TORCH_HOME=str(cache/'torch'),TRITON_CACHE_DIR=str(cache/'triton'))


def check_ollama(directory):
    """Match the verified Windows x64 0.40.22 runtime, even in external mode."""
    import ctypes
    import hashlib
    cuda = directory / 'lib/ollama/cuda_v12'
    pins = {
        directory/'ollama.exe': '617acbf666264a4cce56b068280261f3e21eda9cc8983dee124c3a2791c6d00f',
        cuda/'cublasLt64_12.dll': 'b7160efa41ababaa605dbc69d3cdea23fa21e54719bdc6be54ba126d77ca5878',
        cuda/'cublas64_12.dll': '09436bd3af657750c325953342e8e0472b880319000591d171f968bdd4a5f34d',
    }
    for path in pins:
        if not path.is_file():
            raise FileNotFoundError(path)
    for path, pin in pins.items():
        with path.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != pin:
                raise ValueError(f'Нужна Ollama 0.40.22. Проверьте {path.name} или выберите установку собственной копии.')
    with os.add_dll_directory(str(cuda)):
        handles = [ctypes.WinDLL(str(cuda / name)) for name in ('cublasLt64_12.dll', 'cublas64_12.dll')]


def check_cuda(cuda):
    if not cuda.is_available() or not cuda.is_bf16_supported():
        raise RuntimeError("Nemotron requires CUDA with BF16 support")


def check(models, external, lab):
    if lab:
        from lab import application, server
        import ssl, sqlite3
        subprocess.run([ROOT/'bin/mpv.exe','--no-config','--version'],check=True,timeout=30,stdout=sys.stderr,stderr=sys.stderr)
    config = dict(python='',components='',allowed_subtitle_catalogs=[])
    if models:
        from engine.shared.model_paths import model_paths, ollama_directory
        python = ROOT/'ai/python.exe'
        ollama = ollama_directory()
        check_ollama(ollama)
        assets = model_paths(models)
        for name, filename in {
                'asr': 'model.bin', 'diarization': 'model.safetensors',
                'demucs': '955717e8-8726e21a.th', 'source_analysis': 'voice-grammar/model.safetensors',
                'zonos_root': 'lm/zonos3_mini/model.pth', 'zonos_runtime': 'zonos3_mini_fast.py'}.items():
            path = Path(assets[name]) / filename
            if not path.is_file():
                raise FileNotFoundError(path)
        for f in (python, ROOT/'voices/voices.json'):
            if not f.is_file():
                raise FileNotFoundError(f)
        config.update(python=str(python),components=str(models),voice_bank=str(ROOT/'voices'),
                      model_assets=assets,ollama_dir=str(ollama),external_ollama=external)
        subprocess.run([python,'-I','-B','-X','utf8','-c',
            'import torch,faster_whisper,demucs_infer,soundfile,langgraph,pydantic; '
            'from engine.pipeline import LocalPipeline; '
            'from engine.audio_translation.workflows import topology; assert "react_v5" in topology(); '
            'from launch import check_cuda; check_cuda(torch.cuda)'],check=True,timeout=180,stdout=sys.stderr,stderr=sys.stderr)
        subprocess.run([python,'-I','-B','-X','utf8','-m','unittest','test_security_boundaries'],
                       check=True,timeout=120,stdout=sys.stderr,stderr=sys.stderr)
    CONFIG.write_text(json.dumps(config,ensure_ascii=False),encoding='utf-8')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--models', type=Path)
    parser.add_argument('--external', action='store_true')
    parser.add_argument('--lab', action='store_true')
    parser.add_argument('--engine', action='store_true')
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    os.chdir(ROOT)
    if args.check:
        environment(args.models,args.external)
        check(args.models,args.external,args.lab)
        return
    cfg=json.loads(CONFIG.read_text(encoding='utf-8'))
    models=Path(cfg['components']) if cfg['components'] else None
    if not args.engine:
        # Save the actual per-user Docker Desktop location before switching to the private profile.
        from lab.features.history import monitoring
    environment(models,cfg.get('external_ollama',False))
    if args.engine:
        command=[cfg['python'],'-B','-X','utf8','-m','engine.server','--components',cfg['components'],
                 '--voice-bank',cfg['voice_bank'],'--model-assets-json',json.dumps(cfg['model_assets']),
                 '--data-dir',str(ROOT/'data/standalone')]
        sys.exit(subprocess.call(command))
    sys.argv=['lab','--data-dir',str(ROOT/'data')]
    if args.no_browser:
        sys.argv.append('--no-browser')
    runpy.run_module('lab',run_name='__main__')


if __name__=='__main__':
    if '--check' in sys.argv:
        CONFIG = ROOT / 'engine-runtime.pending'
        import contextlib
        import traceback
        with (ROOT/'setup-check.log').open('w',encoding='utf-8') as log:
            with contextlib.redirect_stderr(log):
                try:
                    main()
                except Exception:
                    traceback.print_exc()
                    sys.exit(1)
    else:
        main()
