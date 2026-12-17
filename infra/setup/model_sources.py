"""Install pinned public model assets into a new, isolated model store."""
import hashlib
import json
from pathlib import Path
import shutil
from zipfile import ZipFile


def extract_engine(archive: Path, prefix: str, target: Path):
    """Select just the ZONOS engine. ZIP names must stay inside the engine."""
    with ZipFile(archive) as z:
        for member in z.infolist():
            if member.is_dir() or not member.filename.startswith(prefix):
                continue
            name = member.filename[len(prefix):]
            if ":" in name or "\\" in name or any(
                    part in {"", ".", ".."} or part.endswith((" ", ".")) for part in name.split("/")):
                raise ValueError(f"Invalid ZONOS path: {name}")
            dest = target / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(member) as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out)
    for name in ("zonos3_mini_fast.py", "vendor/zonos3/utils/release.py"):
        if not (target / name).is_file():
            raise ValueError(f"Incomplete ZONOS engine: {name}")


def ollama_manifest(raw: bytes, spec: dict) -> bytes:
    """Reproduce the verified Ollama import without starting a server or changing user data."""
    source = json.loads(raw)

    def descriptor(entry):
        return {key: entry[key] for key in ("mediaType", "digest", "size")}

    # Ollama retains the upstream manifest itself as the last layer.
    meta = dict(mediaType=source["mediaType"], digest="sha256:" + hashlib.sha256(raw).hexdigest(),
                size=len(raw))
    local = dict(schemaVersion=source["schemaVersion"], mediaType=source["mediaType"],
                 config=descriptor(source["config"]),
                 layers=[descriptor(entry) for entry in source["layers"]] + [meta])
    data = json.dumps(local, separators=(",", ":")).encode("utf-8")
    if hashlib.sha256(data).hexdigest() != spec["sha256"]:
        raise ValueError("Unexpected QVikhr model manifest")
    return data


def install(models: Path, fetch):
    """fetch(url, sha256) must return an already verified cache file."""
    spec = json.loads(Path(__file__).with_suffix(".json").read_bytes())
    vendor = spec["vendor"]
    extract_engine(fetch(vendor["url"], vendor["sha256"]), vendor["prefix"], models / vendor["path"])
    for item in spec["files"]:
        src = fetch(item["url"], item["sha256"])
        dest = models / item["path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        with src.open("rb") as stream, dest.open("xb") as out:
            shutil.copyfileobj(stream, out, length=4 * 1024 * 1024)
    ollama = spec["ollama"]
    manifest = ollama_manifest((models / ollama["source"]).read_bytes(), ollama)
    dest = models / ollama["path"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("xb") as out:
        out.write(manifest)
