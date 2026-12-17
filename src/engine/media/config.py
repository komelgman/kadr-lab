"""Locations of the local inference assets. No imports of model code."""
from pathlib import Path
from engine.shared.model_paths import model_paths

class MediaConfig:
    def __init__(self, components, voice_bank=None, runtime_directory=None, model_assets=None):
        self.components = Path(components).resolve()
        self.voice_bank = Path(voice_bank).resolve() if voice_bank else None
        self.runtime_directory=Path(runtime_directory).resolve() if runtime_directory else None
        defaults = model_paths(self.components)
        assets = defaults | (model_assets or {})
        from engine.contracts import ModelAssets
        self.assets = ModelAssets.model_validate(assets).model_dump()
        if self.assets["diarization"] is None:
            self.assets["diarization"] = defaults["diarization"]
