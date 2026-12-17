"""Verify the unpacked Garden EN 1.0.0 release without running models."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from lab.features.evaluation.dataset import GoldenRelease


MANIFEST_SHA256 = '7c76f9978ef2c84456216d23309209031697db5b39d2bfe2229f53e453fc9c14'


def check_garden(root):
    root = Path(root)
    if sha256((root / 'manifest.json').read_bytes()).hexdigest() != MANIFEST_SHA256:
        raise ValueError('Expected the original Garden EN 1.0.0 manifest.')
    release = GoldenRelease(root)
    if release.manifest_sha256 != MANIFEST_SHA256:
        raise ValueError('Garden EN manifest changed during verification.')
    for path in release.files:
        if path not in release.hashes:
            release.read(path)
    return dict(edition=release.manifest['edition'], files=len(release.hashes),
                clips=list(release.inputs), references=len(release.reference),
                reference_sha256=release.manifest['reference_sha256'])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, required=True, help='Directory containing manifest.json.')
    args = parser.parse_args(argv)
    try:
        result = check_garden(args.dataset)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
