"""Build a source-only Windows web installer. No models or binary cache required."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / 'src'
ASSETS = SRC.parent / 'assets'


def repository():
    name = (ASSETS / 'repository.txt').read_text('ascii').strip()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*', name):
        raise ValueError('Expected owner/repository in assets/repository.txt')
    return name


def stage(folder):
    for package in ('engine', 'lab'):
        for file in (SRC / package).rglob('*'):
            if file.suffix in {'.py','.js','.css','.html','.lua','.md'} and file.is_file():
                target = folder / file.relative_to(SRC)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, target)
    stand = HERE.parent / "observability"
    for file in ("compose.yaml", "provider.yaml", "dashboards/overview.json", "dashboards/detail.json",
                 "dashboards/traces.json", "dashboards/playback.json"):
        target = folder / "infra/observability" / file
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(stand / file, target)
    shutil.copyfile(SRC / 'tests/test_security_boundaries.py', folder / 'test_security_boundaries.py')
    shutil.copyfile(HERE / 'launch.py', folder / 'launch.py')
    (folder / 'runtime').mkdir()
    (folder / 'runtime/python314._pth').write_text('.\nLib\nDLLs\n..\n', encoding='ascii')
    for name in ('provision.py', 'model_sources.py', 'model_sources.json', 'runtime_sources.py'):
        shutil.copyfile(HERE / name, folder / name)
    for lock in HERE.glob('runtime_sources*.json'):
        shutil.copyfile(lock, folder / lock.name)
    (folder / 'repository.txt').write_text(repository() + '\n', encoding='ascii')


def packages(*, include_defines=False):
    """Generate the exact Inno [Files] entries, including verified local mirrors."""
    sources = json.loads((HERE / 'package_sources.json').read_bytes())
    base = f'https://github.com/{repository()}/releases/download'
    lines = []
    defines = []

    python = json.loads((HERE / 'runtime_sources.json').read_bytes())['python']
    sources['python'].update(url=f"{base}/{python['tag']}/{python['file']}", sha256=python['sha256'])
    for group, keys in [('test-set', ('dialogues', 'fleurs')), ('voices', ('voices',))]:
        release = json.loads((ASSETS / group / 'release.json').read_bytes())
        for key in keys:
            matches = [f for f in release['files'] if f['name'].startswith(f'kadr-{key}-')]
            if len(matches) != 1:
                raise ValueError(f'Expected one {key} package in {group}/release.json')
            item = matches[0]
            sources[key].update(url=f"{base}/{release['tag']}/{item['name']}", sha256=item['sha256'])

    def package(key):
        item = sources[key]
        url, digest, size = item['url'], item['sha256'], item['external_size']
        # Only literal release URLs and filenames may enter the generated Inno script.
        match = re.fullmatch(r'https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+/releases/download/'
                             r'[A-Za-z0-9][A-Za-z0-9_.-]*/([A-Za-z0-9][A-Za-z0-9_.-]*)', url)
        if key == 'vulkan':
            match = re.fullmatch(r'https://sdk\.lunarg\.com/sdk/download/(?P<ver>\d+\.\d+\.\d+\.\d+)/windows/'
                                 r'(?P<archive>VulkanRT-X64-(?P=ver)-Components\.zip)', url)
        if not match or not re.fullmatch('[a-f0-9]{64}', digest) or type(size) is not int or size <= 0:
            raise ValueError(f'Invalid package source for {key}')
        # The lab launches this exact executable from its bin directory.
        if key == 'torrserver' and match[1] != 'TorrServer-windows-amd64.exe':
            raise ValueError('Unexpected TorrServer executable name')
        if include_defines and key in ('dialogues', 'fleurs', 'torrserver'):
            defines.append(f'#define {key.capitalize()}File "{match[1]}"')
        return match['archive'] if key == 'vulkan' else match[1], url, digest, size

    def archive(key, dest, component, condition=''):
        name, url, digest, size = package(key)
        src = f'{{src}}\\{name}'
        present = f"FileExists(ExpandConstant('{src}'))"
        opts = 'external recursesubdirs extractarchive ignoreversion'
        if component in ('dialogues', 'fleurs'):
            opts += ' uninsneveruninstall'
        prefix = f'DestDir: "{dest}"; Components: {component}; ExternalSize: {size}; Hash: "{digest}"; Flags: {opts}'
        lines.append(f'Source: "{url}"; DestName: "{name}"; {prefix} download; Check: {condition}not {present}')
        lines.append(f'Source: "{src}"; {prefix}; Check: {condition}{present}')

    archive('python', r'{app}\runtime', 'lab or engine')
    archive('mpv', r'{app}\bin', 'lab')
    archive('vulkan', r'{tmp}\vulkan', 'lab', 'NeedsVulkan and ')
    folder = Path(package('vulkan')[0]).stem
    for member, size in [(r'x64\vulkan-1.dll', 1729464), ('VulkanRT-License.txt', 4008)]:
        lines.append(rf'Source: "{{tmp}}\vulkan\{folder}\{member}"; DestDir: "{{app}}\bin"; '
                     f'ExternalSize: {size}; Flags: external ignoreversion; Components: lab; Check: NeedsVulkan')
    for key in ('dialogues', 'fleurs'):
        archive(key, rf'{{app}}\datasets\{key}-v1', key)
    archive('voices', r'{app}\voices', 'engine')
    archive('ollama', r'{app}\private\Programs\Ollama', 'engine', 'OwnOllama and ')
    torr_name, torr_url, torr_pin, torr_size = package('torrserver')
    ts = f'DestDir: "{{app}}\\bin"; Hash: "{torr_pin}"; Flags: external ignoreversion'
    lines.extend([f'Source: "{{src}}\\{torr_name}"; {ts}; Components: torrserver; Check: HasServer',
                  f'Source: "{torr_url}"; DestName: "{torr_name}"; ExternalSize: {torr_size}; {ts} download; Components: torrserver; Check: not HasServer'])
    return '\n'.join(defines + lines) + '\n'


def build(args, folder):
    stage(folder)
    (folder.parent/'packages.iss').write_text(packages(include_defines=True), encoding='utf-8-sig')
    subprocess.run([args.compiler,'/Qp','/O'+str(args.out),'/DStage='+str(folder),
                    HERE / 'KadrSetup.iss'],check=True)
    with (args.out / 'KadrSetup.exe').open('rb') as exe:
        print('KadrSetup.exe',hashlib.file_digest(exe, 'sha256').hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--compiler', default='ISCC.exe')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out) as tmp:
        build(args, Path(tmp)/'payload')
