"""Resolve the CUDA toolchain packaged beside the actually imported Triton."""
import importlib.util
import os
from pathlib import Path


def configure_triton(*,environ=None,package_root=None,windows=None):
    environ=os.environ if environ is None else environ
    windows=os.name=='nt' if windows is None else windows
    if not windows or environ.get('CUDA_PATH') or environ.get('CUDA_HOME'):return None
    if package_root is None:
        try:spec=importlib.util.find_spec('triton')
        except (ImportError,ValueError):return None
        if spec is None or not spec.origin:return None
        package_root=Path(spec.origin).parent
    root=Path(package_root)/'backends'/'nvidia'
    if not all((root/part).is_file() for part in ('bin/ptxas.exe','include/cuda.h','lib/x64/cuda.lib')):return None
    environ['CUDA_PATH']=str(root)
    return str(root)
