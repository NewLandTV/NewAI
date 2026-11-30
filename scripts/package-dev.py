"""Package the committed NewAI tree and an optional CI-built Windows audio DLL."""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile


def build(version, commit, output, native_dll=None):
    prefix = f'NewAI-{version}/'
    archive = subprocess.check_output(['git', 'archive', '--format=zip', '--prefix', prefix, commit])
    output.mkdir(parents=True, exist_ok=True)
    path = output / f'NewAI-{version}-windows.zip'
    launcher = prefix + 'NewAI.cmd'
    with ZipFile(BytesIO(archive)) as source, ZipFile(path, 'w', compression=ZIP_DEFLATED) as package:
        source.getinfo(launcher)  # A ZIP without its launcher is not an installer.
        for item in source.infolist():
            data = source.read(item)
            if item.filename == launcher:
                data = data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
            package.writestr(item, data)
        if native_dll:
            package.write(native_dll, prefix + 'native/build/newai_pcm.dll')
    with path.open('rb') as handle:
        digest = hashlib.file_digest(handle, 'sha256').hexdigest()
    (output / 'SHA256SUMS.txt').write_text(f'{digest}  {path.name}\n', encoding='ascii')
    print(path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--commit', default='HEAD')
    parser.add_argument('--native-dll', type=Path)
    args = parser.parse_args()
    manifest = json.loads(subprocess.check_output(['git', 'show', f'{args.commit}:package.json']))
    build(f'v{manifest["version"]}', args.commit, args.output, args.native_dll)
