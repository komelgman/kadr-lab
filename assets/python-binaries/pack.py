"""Package the PSF x64 runtime for a relocatable Kadr installation."""
import hashlib
from pathlib import Path
import sys
import zipfile

VERSION = "3.14.11"
URL = f"https://api.nuget.org/v3-flatcontainer/python/{VERSION}/python.{VERSION}.nupkg"
SHA256 = "8a4fa1ea5416120d30b6488ac4757cd0ccca3f132e3b7da22d696ccad30090ae"


def pack(source: Path, output: Path):
    if hashlib.sha256(source.read_bytes()).hexdigest() != SHA256:
        raise ValueError("Unexpected CPython distribution")
    output.mkdir(parents=True, exist_ok=True)
    filename = output / f"kadr-python-{VERSION}-win-x64.zip"
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(filename, "x") as dst:
        for name in sorted(src.namelist()):
            if not name.startswith("tools/") or name.endswith("/"):
                continue
            relative = name[6:]
            if relative.startswith("/") or ".." in relative.split("/") or "\\" in relative:
                raise ValueError("Unsafe package path")
            info = zipfile.ZipInfo(relative)
            info.create_system = 0
            info.external_attr = 32
            dst.writestr(info, src.read(name))
    digest = hashlib.sha256(filename.read_bytes()).hexdigest()
    filename.with_suffix(".zip.sha256").write_bytes(f"{digest}  {filename.name}\n".encode())
    print(digest, filename.name, filename.stat().st_size)


if __name__ == "__main__":
    pack(Path(sys.argv[1]), Path(sys.argv[2]))
