"""Activate bundled runtime sources in the user's writable area, not inside the app."""
from hashlib import file_digest
import json
import os
from pathlib import Path, PurePosixPath
import re
from stat import S_ISLNK
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def user_home():
    if os.name == 'nt':
        return Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'NewAI'
    return Path.home() / '.config' / 'newai'


def activate(archive, parent):
    with archive.open('rb') as content:
        digest = file_digest(content, 'sha256').hexdigest()
    with ZipFile(archive) as data:
        version = json.loads(data.read('package.json'))['version']
        if not isinstance(version, str) or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-dev)?', version):
            raise RuntimeError('앱에 포함된 버전 정보가 올바르지 않아요.')
        root = parent / f'{version}-{digest[:16]}'
        stamp = '.newai-runtime-ready'

        def ready():
            try:
                return not root.is_symlink() and (root / stamp).read_text(encoding='ascii') == digest
            except OSError:
                return False

        if ready():
            return root
        if root.exists() or root.is_symlink():
            raise RuntimeError('이 버전의 전용 실행 환경이 올바르지 않아요. 기존 폴더를 덮어쓰지 않았어요.')
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(dir=parent) as scratch:
            stage = Path(scratch) / 'runtime'
            stage.mkdir(mode=0o700)
            for item in data.infolist():
                path = PurePosixPath(item.filename)
                if (not path.parts or path.is_absolute() or '..' in path.parts or '\\' in item.filename or
                        ':' in item.filename or S_ISLNK(item.external_attr >> 16) or item.filename == stamp):
                    raise RuntimeError('앱 실행 파일의 압축 내용이 올바르지 않아요.')
            data.extractall(stage)
            for path in ('NewAI.ico', 'model/workbench-service.mjs', 'integrations/ai-project/ua_live.py'):
                if not (stage / path).is_file():
                    raise RuntimeError('앱 실행에 필요한 파일을 찾지 못했어요.')
            (stage / stamp).write_text(digest, encoding='ascii')
            try:
                stage.rename(root)
            except OSError:
                if not ready():
                    raise
        return root


def runtime_root():
    if getattr(sys, 'frozen', False):
        return activate(Path(sys._MEIPASS) / 'newai-runtime.zip', user_home() / 'desktop')
    return Path(__file__).resolve().parents[2]
