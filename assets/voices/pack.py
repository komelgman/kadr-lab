"""Build the single-voice release from its approved synthetic WAV."""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo


def pack(reference: Path, output: Path):
    audio = reference.read_bytes()
    digest = hashlib.sha256(audio).hexdigest()
    if digest != "810fc7415144d386eaea79a784615b18c3e9f6bed1e961ae3015df476133dac3":
        raise ValueError("Expected the approved synthetic VoxCPM2 reference")
    voice = {
        "id": "voxcpm-neutral",
        "name": "Нейтральный мужской голос",
        "kind": "synthetic_voice_design",
        "active": True,
        "reference_is_synthetic": True,
        "reference_file": "voxcpm-neutral/reference.wav",
        "reference_sha256": digest,
        "reference_design": {"model": "VoxCPM2", "language": "ru", "seed": 142},
        "reference_transcript": "В комнате было тихо. На столе лежала книга. Я подошёл к окну и посмотрел на улицу. Скоро должны вернуться остальные. Пока я спокойно жду здесь.",
    }
    manifest = json.dumps({"voices": [voice]}, ensure_ascii=False, indent=2)
    checksum_path = output.with_suffix(".zip.sha256")
    if checksum_path.exists():
        raise FileExistsError(checksum_path)
    with ZipFile(output, "x") as archive:
        for name, data in [("voices.json", manifest.encode()), (voice["reference_file"], audio)]:
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data)
    checksum = hashlib.sha256(output.read_bytes()).hexdigest()
    with checksum_path.open("xb") as stream:
        stream.write(f"{checksum}  {output.name}\n".encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    pack(args.reference, Path("kadr-voices-1.0.0.zip"))
