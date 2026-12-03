# Build with scripts/package-desktop.py. Each platform uses its own Python and Qt wheels.
import os
from pathlib import Path
import sys

root = Path(SPECPATH).parent
icon = os.environ['NEWAI_BUILD_ICON']
version = os.environ['NEWAI_BUILD_VERSION']
bundle_files = [(os.environ['NEWAI_BUILD_RUNTIME'], '.'), (os.environ['NEWAI_BUILD_NOTICES'], 'THIRD-PARTY')]
options = {'icon': icon} if sys.platform in ('win32', 'darwin') else {}
if sys.platform == 'win32':
    options['version'] = os.environ['NEWAI_BUILD_VERSION_FILE']

a = Analysis([str(root / 'integrations/ai-project/ua_desktop.py')],
             datas=bundle_files, excludes=['tkinter'], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='NewAI', console=False, upx=False, **options)
app = COLLECT(exe, a.binaries, a.datas, name='NewAI', upx=False)
if sys.platform == 'darwin':
    app = BUNDLE(app, name='NewAI.app', icon=icon, bundle_identifier='com.newlandtv.newai', info_plist={
        'CFBundleVersion': version.removesuffix('-dev'),
        'CFBundleShortVersionString': version.removesuffix('-dev'),
        'NewAIVersion': version,
        'NSMicrophoneUsageDescription': 'NewAI는 사용자가 직접 실행한 비공개 SMD 장면의 입력에만 마이크를 사용합니다.',
    })
