"""Install the checked Windows x64 Python environment from the release lock."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import unquote, urlsplit
import zipfile


def load_lock():
    return json.loads(Path(__file__).with_suffix('.json').read_text('utf-8'))


def filename(item):
    url = urlsplit(item['url'])
    name = unquote(url.path.rsplit('/', 1)[-1])
    if (url.scheme != 'https' or url.netloc not in {
        'files.pythonhosted.org', 'download.pytorch.org', 'download-r2.pytorch.org'
    } or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+\-]*\.(whl|tar\.gz)', name)):
        raise ValueError('Invalid Python distribution URL')
    return name


def install_group(python, packages, destination, fetch, work, env):
    # Pip needs the original distribution names. The downloader stores by SHA-256.
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        stage = Path(tmp)
        requirements = []
        for item in packages.values():
            name = filename(item)
            pin = item['sha256']
            if not re.fullmatch('[a-f0-9]{64}', pin):
                raise ValueError(f'Invalid SHA-256 for {name}')
            source = fetch(item['url'], pin)
            try:
                os.link(source, stage / name)
            except OSError:
                shutil.copyfile(source, stage / name)
            requirements.append(f'./{name} --hash=sha256:{pin}')
        lock = stage / 'requirements.txt'
        lock.write_text('\n'.join(requirements) + '\n', encoding='ascii')
        command = [python, '-I', '-B', '-m', 'pip', '--isolated', '--disable-pip-version-check',
                   'install', '--no-index', '--no-cache-dir', '--no-deps', '--no-compile',
                   '--no-build-isolation', '--require-hashes', '-r', lock]
        if destination:
            command.extend(['--target', destination])
        subprocess.run(command, cwd=stage, env=env, check=True)


def install(app: Path, models: Path, cache: Path, repository: str, fetch, *, bootstrap=None):
    """fetch(url, sha256) returns a verified local file. Never use a system Python."""
    lock = load_lock()
    spec = lock['python']
    base = app / 'ai'
    packages = models / 'nemotron/packages'
    if base.exists() or packages.exists():
        raise FileExistsError('Python installation requires empty destinations')
    python = base / 'python.exe'
    cache.mkdir(parents=True, exist_ok=True)
    system = Path(os.environ['SystemRoot'])
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ('CONDA_', 'PIP_', 'PYTHON', 'VIRTUAL_ENV', 'SETUPTOOLS_'))}
    env.update(PATH=os.pathsep.join(map(str, [base, base / 'Scripts',
                                             system / 'System32', system])), PIP_CONFIG_FILE=os.devnull)
    if bootstrap is not None:
        # Inno already verified and extracted the same runtime for the installer.
        if bootstrap != app / 'runtime' or bootstrap.is_symlink() or bootstrap.is_junction():
            raise ValueError('Invalid installer runtime directory')
        shutil.copytree(bootstrap, base, ignore=shutil.ignore_patterns('python314._pth', '__pycache__'))
    else:
        url = f"https://github.com/{repository}/releases/download/{spec['tag']}/{spec['file']}"
        archive = fetch(url, spec['sha256'])
        base.mkdir()
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(base)
    # The two pure Python source releases build locally with pinned build tools.
    # Keep their tools separate from both application dependencies and Nemotron.
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        work = Path(tmp)
        env.update(TMP=tmp, TEMP=tmp)
        subprocess.run([python, '-I', '-B', '-m', 'venv', work / 'build'],
                       env=env, cwd=base, check=True)
        builder = work / 'build/Scripts/python.exe'
        install_group(builder, lock['build'], None, fetch, work, env)
        install_group(builder, lock['engine'], base / 'packages', fetch, work, env)
        install_group(builder, lock['nemotron'], packages, fetch, work, env)
    # app is the only extra import root, for engine and the installation checks.
    (base / 'python314._pth').write_text('.\nLib\nDLLs\npackages\n..\n', encoding='ascii')
