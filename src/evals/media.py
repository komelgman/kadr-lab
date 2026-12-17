"""Select the registered video and audio track for real playback checks."""
from lab.features.evaluation.dataset import GoldenRelease


def playback_variant(root, clip):
    release = GoldenRelease(root)
    if clip not in release.variants:
        raise ValueError(f'Unknown clip: {clip}')
    variants = release.variants[clip]
    media = next((v for v in variants if v['kind'] == 'preview'), variants[0])
    release.read(media['relative_path'])
    return media
