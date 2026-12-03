"""Check the artifacts users will actually extract or install, using an empty profile."""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def run(command, env, cwd, seconds=60):
    subprocess.run([str(arg) for arg in command], cwd=cwd, env=env, timeout=seconds, check=True)


def check_smoke(app, profile, working, version, env):
    run([app, '--smoke', '--smoke-tools'], env, working)
    root, = (profile / 'desktop').iterdir()
    assert root.name.startswith(version + '-')
    assert json.loads((root / 'package.json').read_text(encoding='utf-8'))['version'] == version
    assert (root / 'model/requirements-voice.txt').is_file()
    assert not (root / 'node_modules').exists() and not (root / 'config.json').exists()
    assert not list(profile.glob('*.session')), 'offline smoke should never open a model connection'
    run([sys.executable, '-c', 'from model.pcm_core import library; assert library()'], env, root)


def check(folder):
    version = json.loads((Path(__file__).resolve().parents[1] / 'package.json').read_text(encoding='utf-8'))['version']
    expected = {}
    for line in (folder / 'SHA256SUMS.txt').read_text(encoding='ascii').splitlines():
        digest, name = line.split('  ', 1)
        assert Path(name).name == name
        expected[name] = digest
    assert len(expected) == (2 if sys.platform == 'win32' else 1)
    for name, digest in expected.items():
        with (folder / name).open('rb') as artifact:
            assert file_digest(artifact, 'sha256').hexdigest() == digest
    portable, = [folder / name for name in expected if name.endswith('.zip')]

    with TemporaryDirectory(prefix='newai-test-') as directory:
        work = Path(directory)
        extracted = work / 'NewAI 실행 검증'
        extracted.mkdir()
        env = {**os.environ, 'QT_QPA_PLATFORM': 'offscreen', 'PYTHONIOENCODING': 'utf-8'}
        if sys.platform == 'win32':
            from ctypes import windll

            with ZipFile(portable) as content:
                content.extractall(extracted)
            home = work / 'portable-profile'
            home.mkdir()
            env['LOCALAPPDATA'] = str(home)
            app = extracted / 'NewAI/NewAI.exe'
            assert windll.shell32.ExtractIconExW(str(app), -1, None, None, 0) > 0
            check_smoke(app, home / 'NewAI', work, version, env)

            installer, = [folder / name for name in expected if name.endswith('-setup.exe')]
            assert windll.shell32.ExtractIconExW(str(installer), -1, None, None, 0) > 0
            installed = work / '설치된 NewAI'
            env['LOCALAPPDATA'] = str(work / 'installed-profile')
            Path(env['LOCALAPPDATA']).mkdir()
            run([installer, '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', f'/DIR={installed}'], env, work, 120)
            profile = Path(env['LOCALAPPDATA']) / 'NewAI'
            check_smoke(installed / 'NewAI.exe', profile, work, version, env)
            run([installed / 'unins000.exe', '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'], env, work)
            assert not (installed / 'NewAI.exe').exists() and (profile / 'desktop').is_dir()
        else:
            run(['ditto', '-x', '-k', portable, extracted], env, work)
            bundle = extracted / 'NewAI.app'
            run(['codesign', '--verify', '--deep', '--strict', bundle], env, work)
            with (bundle / 'Contents/Info.plist').open('rb') as manifest:
                info = plistlib.load(manifest)
            assert info['NewAIVersion'] == version and info['NSMicrophoneUsageDescription']
            assert (bundle / 'Contents/Resources/NewAI.icns').is_file()
            env['HOME'] = str(work / 'mac-profile')
            Path(env['HOME']).mkdir()
            check_smoke(bundle / 'Contents/MacOS/NewAI', Path(env['HOME']) / '.config/newai', work, version, env)
    print(f'Checksums, activated runtime, audio helper, and native app startup passed for v{version}.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    check(parser.parse_args().folder.resolve())
