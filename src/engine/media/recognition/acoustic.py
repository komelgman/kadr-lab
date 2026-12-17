"""Local audEERING acoustic hints. Heavy dependencies belong to the media worker."""
import hashlib
import math


MODEL = 'audeering/wav2vec2-large-robust-24-ft-age-gender'
REVISION = 'bad2737f529168bc3d3fcd97edfaba9583c7d36d'
FILES = {
    'model.safetensors': '5868cc9548a1dba701654ae4e0599104ba734eb0b3f0a03384f9180d2dfb06a5',
    'config.json': 'ba3723c2258e4d5531e0fb51956d7b64389cfebeadc311e96df10c312a1c08b2',
    'preprocessor_config.json': '60ca5a31e13f69ee2fbf147504c8676db5f6398fd7a6b12294341dff838edfcf',
}
LABELS = ('female', 'male', 'child')
THRESHOLD = .9


def acoustic_profile():
    return dict(acoustic=MODEL, revision=REVISION, acoustic_threshold=THRESHOLD,
                acoustic_sampling='whole_then_exclusive_v1',
                acoustic_sha256=FILES['model.safetensors'])


def voice_hint(scores):
    """The two ends of a long passage must agree. Child implies no gender hint."""
    labels = set()
    confidence = 1.0
    for row in scores:
        if len(row) != len(LABELS) or not all(math.isfinite(p) for p in row):
            raise ValueError('Некорректный результат audEERING.')
        best = max(range(len(row)), key=row.__getitem__)
        labels.add(LABELS[best])
        confidence = min(confidence, float(row[best]))
    if not labels:
        return 'unknown', None
    if len(labels) != 1 or 'child' in labels or confidence < THRESHOLD:
        return 'unknown', confidence
    return labels.pop(), confidence


_VOICE_RATE = 16000
_MIN_VOICE_SAMPLES = 19200  # 1.2 s of one speaker in the current window


def _speaker_audio(audio, turns, speaker):
    """Preserve established classifier inputs. Salvage exclusive samples only on shortage."""
    import numpy as np

    def span(turn):
        start = max(0, round(turn['start'] * _VOICE_RATE))
        stop = min(len(audio), max(0, round(turn['end'] * _VOICE_RATE)))
        return slice(start, stop)

    own = [t for t in turns if t['speaker'] == speaker]
    others = [t for t in turns if t['speaker'] != speaker]
    whole = [t for t in own if not any(
        min(t['end'], o['end']) - max(t['start'], o['start']) > .02 for o in others)]
    joined = np.concatenate([audio[span(t)] for t in whole]) if whole else audio[:0]
    if len(joined) >= _MIN_VOICE_SAMPLES or len(whole) == len(own):
        return joined, 'whole_turns'

    # Mask only the classifier input. Keep the original turns for speaker attribution.
    exclusive = np.zeros(len(audio), dtype=bool)
    for t in own:
        exclusive[span(t)] = True
    for t in others:
        exclusive[span(t)] = False
    return audio[exclusive], 'exclusive'


def voice_parts(joined):
    sample = joined[:_VOICE_RATE * 12]
    if len(sample) >= 4 * _VOICE_RATE:
        return [sample[:3 * _VOICE_RATE], sample[-3 * _VOICE_RATE:]]
    return [sample]


class AudEeringClassifier:
    def __init__(self, directory):
        # Validate once at cold start, never in the per-utterance path.
        for name, expected in FILES.items():
            with (directory / name).open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                    raise ValueError(f'Неверная версия файла audEERING: {name}')

        from safetensors import safe_open
        from transformers import Wav2Vec2FeatureExtractor, Wav2Vec2Model

        self.processor = Wav2Vec2FeatureExtractor.from_pretrained(directory, local_files_only=True)
        encoder, info = Wav2Vec2Model.from_pretrained(
            directory, local_files_only=True, output_loading_info=True)
        if info['missing_keys'] or encoder.config.id2label != dict(enumerate(LABELS)):
            raise ValueError('Несовместимая модель audEERING.')
        self.encoder = encoder.eval()
        # The checkpoint has separate age and gender heads. We only use gender.
        with safe_open(str(directory / 'model.safetensors'), framework='pt', device='cpu') as f:
            self.weights = {k: f.get_tensor(k) for k in f.keys() if k.startswith('gender.')}

    def predict(self, parts):
        import torch
        from torch.nn.functional import linear

        # Equal lengths allow mean pooling without padding affecting the score.
        if len({len(part) for part in parts}) != 1:
            raise ValueError('Ожидаются фрагменты одинаковой длины.')
        w = self.weights
        with torch.inference_mode():
            inputs = self.processor(parts, sampling_rate=16000, return_tensors='pt')
            pooled = self.encoder(inputs.input_values).last_hidden_state.mean(1)
            hidden = linear(pooled, w['gender.dense.weight'], w['gender.dense.bias']).tanh()
            logits = linear(hidden, w['gender.out_proj.weight'], w['gender.out_proj.bias'])
            return voice_hint(logits.softmax(-1).tolist())
