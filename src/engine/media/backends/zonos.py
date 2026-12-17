"""Local ZONOS adapter; third-party runtime and weights are explicit assets."""
import base64,importlib.util,os,time
from pathlib import Path
import numpy as np
import soundfile as sf
import torch

def timed(fn):
    torch.cuda.synchronize()
    start = time.perf_counter()
    value = fn()
    torch.cuda.synchronize()
    return value, time.perf_counter() - start

def load_zonos(model_root, engine_dir, clip, backend, segment_references, max_tokens=300, reference_paths=None, embedding_paths=None,
               reference_code_paths=None, cancelled=None):
    import triton
    os.environ['CC']=str(Path(triton.__file__).parent/'runtime/tcc/tcc.exe')
    engine_dir=Path(engine_dir);model_root=Path(model_root)
    import sys
    sys.path.insert(0, str(engine_dir / 'vendor'))
    from zonos3.utils import release
    from zonos3.reference.synth import ReferenceAssets, synthesize
    from zonos3.reference.lm import Zonos3LM
    from zonos3.models.text_extra import TextExtraRows
    from zonos3.tokenizer.dual_reference import encode_dual_reference
    from zonos3.tts.laci import discover_laci_heads

    release.set_local_root(str(model_root))
    bundle = str(engine_dir / 'assets/steering/studio_bundle_mect60k_x10.json')
    heads = discover_laci_heads(str(engine_dir / 'assets/laci_heads'))
    assets = ReferenceAssets.load(steer_bundle=bundle, laci_heads=heads)
    paths = [Path(p) for p in reference_paths] if reference_paths is not None else [Path(clip['reference'])]
    if segment_references:
        raise ValueError('Provide explicit reference paths; segmented experiment mode is not a runtime API')
    embeddings = []
    for path in (embedding_paths or []):
        vector = np.load(path, allow_pickle=False)
        if vector.size != 192 or not np.isfinite(vector).all():
            raise ValueError('ZONOS needs a finite 192-dimensional embedding')
        embeddings.append(base64.b64encode(Path(path).read_bytes()).decode('ascii'))
    def encode_references():
        references = []
        for path in paths:
            reference, rate = sf.read(path, dtype='float32', always_2d=True)
            references.append(encode_dual_reference(torch.from_numpy(reference.T.copy()),
                              rate, max_seconds=60, device='cuda:0'))
        return references
    threads = torch.get_num_threads()
    matmul_tf32 = torch.backends.cuda.matmul.allow_tf32
    cudnn_tf32 = torch.backends.cudnn.allow_tf32
    try:
        codes, reference_s = timed(encode_references)
    finally:
        torch.set_num_threads(threads)
        torch.backends.cuda.matmul.allow_tf32 = matmul_tf32
        torch.backends.cudnn.allow_tf32 = cudnn_tf32
    for path in (reference_code_paths or []):
        preset = np.load(path, allow_pickle=False)
        if (preset.ndim != 2 or preset.shape[1] != 10 or not len(preset)
                or not np.issubdtype(preset.dtype, np.integer) or preset.min() < 0 or preset.max() >= 4096):
            raise ValueError('Invalid 10-codebook ZONOS reference')
        codes.append(preset[:900])

    if backend == 'fast':
        spec = importlib.util.spec_from_file_location('zonos_fast', engine_dir / 'zonos3_mini_fast.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        reason = module.availability('cuda:0', torch.bfloat16)
        if reason:
            raise RuntimeError(reason)
        runner, load_s = timed(lambda: module.Zonos3MiniFastRunner(
            str(model_root), 'cuda:0', torch.bfloat16, assets, bundle, heads))

        def run(request):
            return runner.generate(request, cancelled or (lambda: False), lambda: None)[0]
    else:
        def load():
            lm = Zonos3LM.load(str(model_root / 'lm/zonos3_mini'), device='cuda', dtype=torch.float32)
            lm.append_text_rows(TextExtraRows.load(str(model_root / 'lm/zonos3_mini/text_rows/pause_tokens_s5000.pt')))
            lm.cast(torch.bfloat16)
            lm.eval()
            return lm
        lm, load_s = timed(load)

        def run(request):
            return synthesize(lm, request, assets=assets, device='cuda').pcm

    def generate(text, seed, *, reference_index=0, speaker_cfg_scale=1.0, temperature=0.75, laci=False,
                 speaker_mode='reference', controls=None, control_spans=None):
        index = seed-42 if segment_references else reference_index
        if speaker_mode == 'reference':
            speaker = dict(speaker_reference_codes=codes[index].tolist())
        elif speaker_mode == 'embedding':
            speaker = dict(speaker_embedding_base64=embeddings[index], speaker_embedding_name='profile.npy')
        else:
            raise ValueError('Unknown speaker mode')
        return np.asarray(run(dict(
            text=text, language='ru', text_normalization=False, seed=seed,
            speaker_mode=speaker_mode, **speaker,
            speaker_cfg_scale=speaker_cfg_scale, controls_cfg_scale=1.0,
            controls=controls, control_spans=control_spans, control_span_follow='reading',
            temperature=temperature, topk=80, top_p=0.69, min_p=0.0,
            repetition_penalty=2.4, repetition_window=96, repetition_codebooks=6,
            condition_buckets=dict(loudness=10, fmax=10, speaking_rate=30),
            decoder='keep2_plain', laci=laci, short_text='auto',
            silence_prefill_frames=3, headroom_db=3.0, fade_out_ms=0.0,
            decode_context=False, max_tokens=max_tokens, stream=False, stream_decode='whole'
        )), dtype=np.float32).reshape(-1)

    def add_reference(path):
        reference, rate = sf.read(path, dtype='float32', always_2d=True)
        threads = torch.get_num_threads()
        try:
            codes.append(encode_dual_reference(torch.from_numpy(reference.T.copy()), rate, max_seconds=60, device='cuda:0'))
        finally:
            torch.set_num_threads(threads)
        return len(codes)-1
    generate.add_reference = add_reference
    fixed_references=len(codes)
    def clear_references():
        del codes[fixed_references:]
    generate.clear_references=clear_references
    return generate, 44100, dict(load_seconds=load_s, reference_seconds=reference_s,
        backend=backend, settings=dict(mode='raw audio reference', decoder='keep2_plain',
        speaker_cfg_scale=1.0, manual_emotion_controls=False))
