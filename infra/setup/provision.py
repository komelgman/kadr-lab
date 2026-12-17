"""Populate a fresh engine installation from verified upstream packages."""
import argparse
import hashlib
import http.client
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request


class SecureRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ValueError("HTTPS required on redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Cache:
    """Content-addressed downloads. Only complete, verified files reach consumers."""
    def __init__(self, folder):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.open = build_opener(SecureRedirect()).open

    def __call__(self, url, sha256):
        if urlsplit(url).scheme != "https" or not re.fullmatch("[0-9a-f]{64}", sha256):
            raise ValueError(f"Invalid source or hash: {url}")
        dest = self.folder / sha256
        part = dest.with_suffix(".part")
        for path in (part, dest):
            if path.is_symlink() or path.is_junction():
                raise ValueError(f"Unexpected cache link: {path}")
        if dest.is_file() and digest(dest) == sha256:
            return dest
        print("Загрузка", url, flush=True)
        for attempt in range(3):
            try:
                self._download(url, part)
                break
            except HTTPError as error:
                if error.code == 416 and part.is_file():
                    if digest(part) == sha256:
                        break
                    part.unlink()
                elif error.code < 500 and error.code not in (408, 429):
                    raise
                if attempt == 2:
                    raise
            except (URLError, TimeoutError, ConnectionError, http.client.HTTPException):
                if attempt == 2:
                    raise
            time.sleep(2 ** attempt)
        if digest(part) != sha256:
            part.unlink()
            raise ValueError(f"SHA-256 mismatch: {url}")
        part.replace(dest)
        return dest

    def _download(self, url, part):
        start = part.stat().st_size if part.exists() else 0
        request = Request(url, headers={"User-Agent": "KadrSetup/0.15"})
        if start:
            request.add_header("Range", f"bytes={start}-")
        with self.open(request, timeout=90) as response:
            if response.status == 200:
                start = 0
            elif response.status != 206 or not response.headers.get("Content-Range", "").startswith(f"bytes {start}-"):
                raise ValueError(f"Invalid byte range for {url}")
            length = int(response.headers.get("Content-Length", 0))
            received = 0
            last = time.monotonic()
            with part.open("ab" if start else "wb") as out:
                while block := response.read(1024 * 1024):
                    out.write(block)
                    received += len(block)
                    if time.monotonic() - last > 1:
                        mb = (start + received) // 1048576
                        print(f"{urlsplit(url).netloc}    {mb} МиБ", flush=True)
                        last = time.monotonic()
            if length and received != length:
                raise ConnectionError(f"Incomplete download: {url}")


def cache_path(app, models):
    if models == app / 'models':
        return app.with_name(app.name + '.kadr-cache')
    cache = models.with_name(models.name + '.kadr-cache')
    if models.is_relative_to(app) or app.is_relative_to(models) or app.is_relative_to(cache):
        raise ValueError('Separate model and application directories must not overlap')
    return cache


def check_space(app, storage, cache):
    """Allow for the peak of pip extraction plus the retained model downloads."""
    gib = 1024 ** 3
    cached = sum(f.stat().st_size for f in cache.iterdir()
                 if re.fullmatch('[a-f0-9]{64}', f.name) and f.is_file() and not f.is_symlink())
    data_needed = 30 * gib + max(0, 26 * gib - cached)
    app_needed = 6 * gib
    if app.stat().st_dev == storage.stat().st_dev:
        data_needed += app_needed
    for directory, needed in ((storage, data_needed), (app, app_needed)):
        if shutil.disk_usage(directory).free < needed:
            raise OSError(f'Недостаточно места. Для {directory} требуется {(needed + gib - 1)//gib} ГиБ.')


def install(app, models, cache, repository, check_args):
    import model_sources
    import runtime_sources
    fetch = Cache(cache)
    if (app / 'ai').exists() or (models.exists() and any(models.iterdir())):
        raise FileExistsError("Installation requires new engine and model directories")
    if models.is_symlink() or models.is_junction():
        raise ValueError("Model directory must not be a link")
    models.parent.mkdir(parents=True, exist_ok=True)
    # Prepare model files beside the chosen destination. An interrupted download
    # cannot be mistaken for a working installation.
    with tempfile.TemporaryDirectory(dir=models.parent, prefix="kadr-") as scratch:
        stage = Path(scratch) / 'models'
        stage.mkdir()
        probe = fetch(f"https://github.com/{repository}/releases/download/voice-probe-v1.0.0/layer16-gpu.npz",
                      "6d24ca0bd4315afa0fd15186d47410f6164fcfbe11faa419321cf67728ef6635")
        model_sources.install(stage, fetch)
        shutil.copyfile(probe, stage / "nemotron/layer16-gpu.npz")
        if models.exists():
            models.rmdir()  # empty only
        stage.rename(models)
        try:
            runtime_sources.install(app, models, cache, repository, fetch, bootstrap=app / 'runtime')
            print("Проверка изолированной среды", flush=True)
            subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', app/'launch.py',
                            '--check', '--models', models, *check_args], check=True)
        except BaseException:
            models.rename(stage)
            ai = app / 'ai'
            if ai.is_dir() and ai.resolve().parent == app.resolve() and not ai.is_junction() and not ai.is_symlink():
                shutil.rmtree(ai)
            raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--models', type=Path, required=True)
    parser.add_argument('--external', action='store_true')
    parser.add_argument('--lab', action='store_true')
    args = parser.parse_args()
    app = Path(__file__).resolve().parent
    repository = (app / 'repository.txt').read_text('ascii').strip()
    flags = (['--external'] if args.external else []) + (['--lab'] if args.lab else [])
    models = args.models.absolute()
    if models.is_symlink() or models.is_junction():
        raise ValueError("Model directory must not be a link")
    models = models.resolve()
    cache = cache_path(app, models)
    if cache.is_symlink() or cache.is_junction():
        raise ValueError("Download directory must not be a link")
    cache.mkdir(parents=True, exist_ok=True)
    try:
        from launch import check_ollama
        import os
        base = Path(os.environ['LOCALAPPDATA']) if args.external else app / 'private'
        check_ollama(base / 'Programs/Ollama')
        check_space(app, models.parent, cache)
        install(app, models, cache, repository, flags)
    except Exception:
        with (cache / "provision.log").open("w", encoding="utf-8") as log:
            traceback.print_exc(file=log)
        raise


if __name__ == "__main__":
    main()
