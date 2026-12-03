"""Opt-in portable Node download; never alters PATH or replaces a tool."""
from hashlib import file_digest
from pathlib import Path, PurePosixPath
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from ua_setup import HOME


NODE_VERSION = '24.22.3'
NODE_SHA256 = 'e612af99f626ab415ea225af6bce5c971feb448cb5cae250bb1c3fa50c5f7d9f'


def install_node(cancel=None):
    if sys.platform != 'win32':
        raise RuntimeError('Windows x64 only')
    parent = HOME / 'tools'
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / 'node'
    if target.exists():
        raise FileExistsError('Existing portable Node')
    package = f'node-v{NODE_VERSION}-win-x64'
    with TemporaryDirectory(dir=parent) as scratch:
        folder = Path(scratch)
        archive = folder / 'node.zip'
        with urlopen(f'https://nodejs.org/dist/v{NODE_VERSION}/{package}.zip', timeout=30) as stream, archive.open('wb') as output:
            remaining = 64 * 1024 * 1024
            while block := stream.read(256 * 1024):
                if cancel and cancel.is_set():
                    raise InterruptedError()
                remaining -= len(block)
                if remaining < 0:
                    raise ValueError('Archive too large')
                output.write(block)
        with archive.open('rb') as handle:
            if file_digest(handle, 'sha256').hexdigest() != NODE_SHA256:
                raise ValueError('Node checksum mismatch')
        with ZipFile(archive) as zip_:
            members = zip_.infolist()
            for member in members:
                parts = PurePosixPath(member.filename).parts
                if not parts or parts[0] != package or '..' in parts or '\\' in member.filename or ':' in member.filename:
                    raise ValueError('Unexpected Node archive layout')
            zip_.extractall(folder)
        extracted = folder / package
        if not all((extracted / path).is_file() for path in ('node.exe', 'node_modules/npm/bin/npm-cli.js')):
            raise ValueError('Node or npm missing')
        if cancel and cancel.is_set():
            raise InterruptedError()
        # On Windows rename rejects an existing target.
        extracted.rename(target)


if __name__ == '__main__':
    install_node()
