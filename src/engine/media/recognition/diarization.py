"""Keep the native Nemotron speaker cache in an isolated, resident media worker."""
import copy
import hashlib
from pathlib import Path
import uuid
from .voice_probe import VoiceProbe, SHA256 as PROBE_SHA256

MODEL = 'nvidia/Nemotron-3-Diarization'
REVISION = '52a432672732425e4c19765b9fec9b5810e6f4ba'
FILES = {
    'model.safetensors': 'c074d86335b3b794f8fa5edc25594558f128bdb3914d27806a3a5a2e44963cb6',
    'config.json': 'dd795ec07ffa09acf18d231aa3fa8642aa5c521760953754e02559a7413b6873',
    'processor_config.json': '91726746788a024a2f0f2f699a6c3667f0d74e6a0e9288fc44fe3018e23af68e',
}
MODE = 'low_latency'


def profile():
    return dict(diarization=MODEL, diarization_revision=REVISION,
                voice_probe='layer16_bf16_if_installed', voice_probe_sha256=PROBE_SHA256,
                diarization_mode=MODE, diarization_required_device='cuda', diarization_dtype='bfloat16',
                diarization_sha256=FILES['model.safetensors'])


class Stream:
    """Adapt arbitrary media windows to the processor's native stride, in samples."""
    def __init__(self, infer, step, first_size, size, left):
        self.infer, self.step = infer, step
        self.first_size, self.size, self.left = first_size, size, left
        self.key = None

    def feed(self, audio, key, start, check):
        import numpy as np
        position = round(start * 16000)
        if self.key != key or abs(self.end - position) > 1:
            self.cache, self.first, self.offset = None, True, 0
            self.pending = np.empty(0, np.float32)
            self.prefix = uuid.uuid4().hex
        # Any cancellation or failure invalidates the partly advanced state.
        self.key = None
        skip = self.window_offset = self.offset
        data = np.concatenate((self.pending, audio))
        frames = []
        while len(data) >= (length := self.first_size if self.first else self.size):
            check()
            mask, self.cache = self.infer(data[:length], self.first, False, self.cache)
            frames.append(mask)
            data = data[self.step - (self.left if self.first else 0):]
            self.first = False
        self.pending = data.copy()
        self.offset = len(data) - (0 if self.first else self.left)
        if self.offset > 0:
            # A media boundary is not end of stream. Preview its tail, commit
            # only complete strides once real right context becomes available.
            check()
            mask, _ = self.infer(data, self.first, True, copy.deepcopy(self.cache))
            frames.append(mask)
        check()
        self.key, self.end = key, position + len(audio)
        if not frames:
            return []
        active = np.concatenate(frames)
        turns = []
        for slot, column in enumerate(active.T):
            changes = np.flatnonzero(np.diff(column, prepend=False, append=False))
            for a, b in changes.reshape(-1, 2):
                left = max(0, int(a)*160 - skip)
                right = min(len(audio), int(b)*160 - skip)
                if left < right:
                    turns.append(dict(start=left/16000, end=right/16000, speaker=slot,
                                      speaker_id=f'source-{self.prefix}-speaker-{slot+1}'))
        return sorted(turns, key=lambda t: t['start'])


class Nemotron:
    def __init__(self, directory):
        self.root = Path(directory)
        self.stream = None
        self.device = None
        self.probe = None
        self.frames = []
        self.layer = None

    def load(self):
        import os
        import sys
        for name, expected in FILES.items():
            with (self.root / name).open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                    raise ValueError(f'Неверная версия файла Nemotron: {name}')
        # The host still uses a different version of Transformers for TTS and audEERING.
        os.environ.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_PROGRESS_BARS='1')
        sys.path.insert(0, str(self.root / 'packages'))
        import torch
        from transformers import AutoModelForAudioFrameClassification, AutoProcessor
        torch.set_num_threads(6)
        self.processor = p = AutoProcessor.from_pretrained(self.root, local_files_only=True)
        self.model = AutoModelForAudioFrameClassification.from_pretrained(
            self.root, local_files_only=True, use_kernels=False).eval()
        p.set_streaming_mode(MODE)
        step = p.num_mel_frames_per_step * p.feature_extractor.hop_length
        self.stream = Stream(self.infer, step, p.num_samples_first_audio_chunk,
                             p.num_samples_per_audio_chunk, step - p.audio_chunk_start(p.num_mel_frames_per_step))

    def _capture(self, module, inputs, output):
        self.layer = output

    def infer(self, audio, first, last, cache):
        import torch
        with torch.inference_mode():
            batch = self.processor(audio, sampling_rate=16000, is_streaming=True,
                                   is_first_audio_chunk=first, is_last_audio_chunk=last)
            batch = {k: v.to('cuda', dtype=torch.bfloat16 if v.is_floating_point() else v.dtype)
                     if torch.is_tensor(v) else v for k, v in batch.items()}
            result = self.model(**batch, speaker_cache=cache)
            mask = result.logits[0].sigmoid().gt(.5).cpu().numpy()
            if self.probe is not None:
                # Each hidden frame covers eight mask steps. The four lookahead
                # frames only belong to this call when previewing the tail.
                count = (len(mask) + 7) // 8
                edge = self.layer.shape[1] - (0 if last else 4)
                if edge < count:
                    raise ValueError('Недостаточно признаков слоя 16.')
                self.frames.append(self.layer[0, edge-count:edge].float().cpu().numpy())
                self.layer = None
            return mask, result.speaker_cache

    def handle(self, action, payload, events):
        if self.stream is None:
            self.load()
        if self.device is None:
            # Place weights during preparation, before TTS and the LLM claim VRAM.
            import torch
            if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
                raise ValueError('Для Nemotron требуется GPU с поддержкой CUDA и BF16.')
            probe = VoiceProbe.load(self.root)
            self.model.to(device='cuda', dtype=torch.bfloat16)
            if probe is not None:
                self.model.model.audio_tower.layers[15].register_forward_hook(self._capture)
                self.probe = probe
            self.device = 'cuda'
        if action == 'prepare':
            return
        audio, key, start = payload
        try:
            turns = self.stream.feed(audio, key, start, events.check)
            if self.probe is not None and turns:
                import numpy as np
                hints = self.probe.classify(np.concatenate(self.frames), turns, len(audio),
                                            self.stream.window_offset)
                for turn in turns:
                    turn['layer16_hint'] = hints.get(turn['speaker'])
            return self.device, turns
        finally:
            self.frames.clear()
            self.layer = None

    def close(self):
        self.stream = None
