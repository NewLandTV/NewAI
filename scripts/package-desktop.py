"""Build native CI artifacts without putting toolchains, dependencies or models in the source tree."""
import argparse
from hashlib import file_digest, sha256
from importlib.metadata import distributions
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
TOP = {'NewAI.ico', 'README.md', 'package.json', 'package-lock.json', 'index.js', 'local-model.js', 'diagnostics.js',
       'conversation.js', 'workbench-client.js', 'discord-voice.js', 'discord-status.json'}
MODEL = {'mindcraft.mjs', 'mindcraft-install.mjs', 'mindcraft-lock.json', 'minecraft-play.mjs',
         'workbench-service.mjs', 'providers.mjs', 'gguf-context.mjs', 'ua-persona.mjs', 'ua-presets.json',
         'fetch_runtime.py', 'speech_runtime.py', 'pcm_core.py', 'requirements-voice.txt', 'context_model.py',
         'ua_runtime.py', 'newai.py', 'daily_model.py', 'daily_dialogues.json', 'prepare_daily.py'}
LICENSES = {'LGPL-3.0-only': 'da7eabb7bafdf7d3ae5e9f223aa5bdc1eece45ac569dc21b3b037520b4464768',
            'GPL-3.0-only': '8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903'}


def ships(name):
    path = PurePosixPath(name)
    return (name in TOP or name == 'ua-activity/ua-character-profile.md' or
            path.parent == PurePosixPath('model') and path.name in MODEL or
            path.parent == PurePosixPath('integrations/ai-project') and path.suffix in ('.py', '.txt', '.md') or
            path.parts[:2] == ('docs', 'wiki') and path.suffix == '.md' or
            path.parent == PurePosixPath('docs/research/ua-n2-queen') and path.suffix in ('.md', '.jsonl') or
            name in ('docs/install-v1.7-dev.md', 'docs/install-v1.7.1-dev.md', 'docs/install-v1.7.2-dev.md',
                     'docs/v1.7.1-report.md', 'docs/v1.7.2-report.md', 'docs/smd-definition.md'))


def runtime(path, native=None):
    listed = subprocess.check_output(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'], cwd=ROOT)
    files = sorted({os.fsdecode(name) for name in listed.split(b'\0') if name and ships(os.fsdecode(name))})
    with ZipFile(path, 'w', compression=ZIP_DEFLATED) as archive:
        for name in files:
            source = ROOT / name
            if source.is_symlink() or not source.is_file():
                raise RuntimeError(f'Invalid runtime source: {name}')
            archive.write(source, name)
        if native:
            expected = {'win32': 'newai_pcm.dll', 'darwin': 'libnewai_pcm.dylib'}.get(sys.platform)
            if native.name != expected or not native.is_file():
                raise RuntimeError('Missing platform audio helper')
            archive.write(native, f'native/build/{expected}')


def notices(folder):
    folder.mkdir()
    shutil.copyfile(ROOT / 'packaging/third-party.md', folder / 'README.md')
    for name, digest in LICENSES.items():
        url = f'https://raw.githubusercontent.com/qt/qtbase/v6.10.1/LICENSES/{name}.txt'
        with urlopen(url, timeout=15) as response:
            text = response.read(65536)
        if sha256(text).hexdigest() != digest:
            raise RuntimeError(f'Unexpected Qt license document: {name}')
        (folder / (name + '.txt')).write_bytes(text)
    # Collect distribution notices without redistributing editable dependencies or user files.
    for distribution in distributions():
        name = distribution.metadata['Name']
        if not name or not re.fullmatch('[A-Za-z0-9_.-]+', name):
            continue
        for item in distribution.files or ():
            if ('.dist-info/' in str(item) and item.name.upper().startswith(('LICENSE', 'COPYING', 'NOTICE'))
                    and (source := Path(distribution.locate_file(item))).is_file()):
                shutil.copyfile(source, folder / f'{name}-{item.name}')


def windows_version(path, version):
    raw = tuple(map(int, version.removesuffix('-dev').split('.'))) + (0,)
    path.write_text(f'''VSVersionInfo(
  ffi=FixedFileInfo(filevers={raw}, prodvers={raw}, mask=0x3f, flags=0, OS=0x40004,
                    fileType=0x1, subtype=0, date=(0,0)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('CompanyName', 'NewLandTV'), StringStruct('FileDescription', 'NewAI Workbench'),
    StringStruct('FileVersion', '{version}'), StringStruct('OriginalFilename', 'NewAI.exe'),
    StringStruct('ProductName', 'NewAI'), StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])])
''', encoding='ascii')


def build(output, work, native, inno, *, smoke_only=False):
    version = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))['version']
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-dev)?', version):
        raise RuntimeError('Invalid desktop version')
    icon = ROOT / 'NewAI.ico'
    if sys.platform in ('darwin', 'win32'):
        from PIL import Image

        with Image.open(icon) as picture:
            image = picture.convert('RGBA')
            if sys.platform == 'darwin':
                icon = work / 'NewAI.icns'
                image.save(icon)
            else:
                icon = work / 'NewAI.ico'
                image.save(icon, sizes=[(size, size) for size in (16, 24, 32, 48, 64, 128, 256)], bitmap_format='bmp')
    archive = work / 'newai-runtime.zip'
    runtime(archive, native)
    notice_folder = work / 'notices'
    notices(notice_folder)
    version_file = work / 'version.txt'
    if sys.platform == 'win32':
        windows_version(version_file, version)
    env = {**os.environ, 'NEWAI_BUILD_ICON': str(icon), 'NEWAI_BUILD_RUNTIME': str(archive),
           'NEWAI_BUILD_NOTICES': str(notice_folder), 'NEWAI_BUILD_VERSION': version,
           'NEWAI_BUILD_VERSION_FILE': str(version_file), 'PYINSTALLER_CONFIG_DIR': str(work / 'cache')}
    dist = output if smoke_only else work / 'dist'
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--distpath', str(dist), '--workpath',
                    str(work / 'pyinstaller'), str(ROOT / 'packaging/newai.spec')], env=env, cwd=ROOT, check=True)
    if smoke_only:
        return
    prefix = f'NewAI-v{version}'
    if sys.platform == 'win32':
        bundle = dist / 'NewAI'
        portable = output / f'{prefix}-windows-x64.zip'
        with ZipFile(portable, 'w', compression=ZIP_DEFLATED) as zip_:
            for file in sorted(bundle.rglob('*')):
                if file.is_file():
                    zip_.write(file, file.relative_to(dist).as_posix())
        subprocess.run([str(inno), f'/DNewAIVersion={version}', f'/DNewAIIcon={icon}', f'/DNewAIOutput={output}',
                        f'/DNewAIBundle={bundle}', str(ROOT / 'packaging/newai.iss')], check=True)
        artifacts = (portable, output / f'{prefix}-windows-x64-setup.exe')
    else:
        arch = {'arm64': 'arm64', 'x86_64': 'x64'}[platform.machine()]
        bundle = dist / 'NewAI.app'
        portable = output / f'{prefix}-macos-{arch}.zip'
        subprocess.run(['codesign', '--verify', '--deep', '--strict', str(bundle)], check=True)
        subprocess.run(['ditto', '-c', '-k', '--sequesterRsrc', '--keepParent', str(bundle), str(portable)], check=True)
        artifacts = (portable,)
    lines = []
    for file in artifacts:
        with file.open('rb') as content:
            lines.append(f'{file_digest(content, "sha256").hexdigest()}  {file.name}\n')
    (output / 'SHA256SUMS.txt').write_text(''.join(lines), encoding='ascii')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--native', type=Path)
    parser.add_argument('--inno', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--runtime-only', action='store_true')
    mode.add_argument('--smoke-only', action='store_true', help='Build a local, unpackaged executable for development checks.')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if args.runtime_only:
        runtime(output / 'newai-runtime.zip', args.native)
        return
    if not args.smoke_only and (sys.platform not in ('darwin', 'win32') or
                                sys.platform == 'win32' and (not args.inno or platform.machine().upper() not in ('AMD64', 'X86_64'))):
        parser.error('Build macOS on macOS; Windows requires an x64 host and --inno pointing to ISCC.exe.')
    with TemporaryDirectory(prefix='newai-desktop-') as directory:
        build(output, Path(directory), args.native, args.inno, smoke_only=args.smoke_only)


if __name__ == '__main__':
    main()
