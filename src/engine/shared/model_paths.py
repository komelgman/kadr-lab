"""Installation paths shared by the lab and engine, without inference dependencies."""
import os
from pathlib import Path


def model_paths(components):
    root = Path(components).resolve()
    return dict(
        asr=str(root / 'whisper-large-v3-turbo'),
        demucs=str(root / 'demucs'),
        zonos_root=str(root / 'ZONOS3-Mini'),
        zonos_runtime=str(root / 'zonos3_mini'),
        source_analysis=str(root / 'streaming'),
        diarization=str(root / 'nemotron'),
    )


def ollama_directory():
    """CUDA libraries and the private server must use the same selected distribution."""
    directory = Path(os.environ.get('KADR_OLLAMA_DIR', ''))
    if not directory.is_absolute():
        raise ValueError('Укажите абсолютный путь к каталогу Ollama в KADR_OLLAMA_DIR.')
    return directory
