"""Local setup helpers; machine preferences and credentials are deliberately separate."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PRESETS = json.loads((ROOT / 'model/ua-presets.json').read_text(encoding='utf-8'))
CONFIG = (Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'NewAI' if os.name == 'nt' else
          Path.home() / '.config' / 'newai') / 'studio-dev.json'
DEFAULTS = {'preset': 'quality', 'ai_project': '', 'obs': False, 'obs_port': '4455', 'obs_source': 'Answer Text',
            'voice': False, 'discord_voice': False, 'vts': False, 'vts_port': '8001', 'vts_idle': 'normal', 'debug': False}
SECRETS = {'obs': 'NEWAI_OBS_PASSWORD', 'discord': 'DISCORD_BOT_TOKEN'}


def read_config(path=CONFIG):
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    config = {key: saved[key] if type(saved.get(key)) is type(default) else default for key, default in DEFAULTS.items()}
    if config['preset'] not in PRESETS:
        config['preset'] = DEFAULTS['preset']
    if config['vts_idle'] not in ('off', 'soft', 'normal'):
        config['vts_idle'] = DEFAULTS['vts_idle']
    return config


def write_config(config, path=CONFIG):
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {key: config[key] for key in DEFAULTS if type(config.get(key)) is type(DEFAULTS[key])}
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as file:
        tmp = Path(file.name)
        try:
            json.dump(payload, file, ensure_ascii=False, indent=2)
        except BaseException:
            file.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def vault():
    if os.name == 'nt':
        from keyring.backends.Windows import WinVaultKeyring
        return WinVaultKeyring()
    if sys.platform == 'darwin':
        from keyring.backends.macOS import Keyring
        return Keyring()
    raise RuntimeError('이 환경에서는 비밀값을 저장하지 않아요. 이번 실행에서만 입력해 주세요.')


def credential(kind, *, value=None, remove=False):
    name = SECRETS[kind]
    service = 'NewLandTV NewAI dev'
    try:
        store = vault()
        if value is not None:
            store.set_password(service, name, value)
        elif remove:
            if store.get_password(service, name) is not None:
                store.delete_password(service, name)
        else:
            return store.get_password(service, name) or ''
    except Exception:
        raise RuntimeError('운영체제의 비밀 보관함을 사용할 수 없어요. 이번 실행에만 입력해 주세요.') from None


def runtime_python(root=ROOT):
    return root / ('.venv/Scripts/python.exe' if os.name == 'nt' else '.venv/bin/python')


def runtime_env(config, *, root=ROOT):
    allowed = {'PATH', 'SYSTEMROOT', 'WINDIR', 'HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP',
               'LANG', 'LC_ALL', 'DISPLAY', 'XDG_RUNTIME_DIR', 'PULSE_SERVER', 'LD_LIBRARY_PATH', 'DYLD_LIBRARY_PATH',
               'TERM', 'COMSPEC', 'PATHEXT', 'NEWAI_MODEL_ROOT', 'VIRTUAL_ENV'}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(NEWAI_ROOT=str(root), NEWAI_PYTHON=str(runtime_python(root)), NEWAI_ENGINE='ua',
               NEWAI_UA_PRESET=config['preset'], NEWAI_LOG='debug' if config['debug'] else 'off',
               NEWAI_VOICE='1' if config['discord_voice'] else '0', NEWAI_OBS_PORT=config['obs_port'],
               NEWAI_OBS_SOURCE=config['obs_source'], NEWAI_VTS_PORT=config['vts_port'],
               NEWAI_VTS_IDLE=config['vts_idle'], PYTHONIOENCODING='utf-8')
    return env


def available_node():
    node = shutil.which('node')
    if not node:
        raise RuntimeError('Node.js 24를 설치한 뒤 이 창을 다시 열어 주세요.')
    check = subprocess.run([node, '--version'], capture_output=True, text=True, timeout=5)
    version = re.match(r'^v(\d+)\.', check.stdout)
    if check.returncode or version is None or int(version[1]) < 24:
        raise RuntimeError('이 테스트판은 Node.js 24 이상이 필요해요.')
    return node


def prepare_steps(config, *, python=sys.executable, root=ROOT):
    node = available_node()
    venv = runtime_python(root)
    if not venv.is_file():
        yield '전용 실행 환경 만들기', [python, '-m', 'venv', str(root / '.venv')]
    if os.name == 'nt':
        npm_cli = Path(node).parent / 'node_modules/npm/bin/npm-cli.js'
        if not npm_cli.is_file():
            raise RuntimeError('공식 Node.js 설치에서 npm을 포함해 설치해 주세요.')
        npm = [node, str(npm_cli)]
    else:
        npm_exe = shutil.which('npm')
        if not npm_exe:
            raise RuntimeError('Node.js와 npm을 함께 설치해 주세요.')
        npm = [npm_exe]
    requirements = HERE / 'requirements-dev.txt'
    yield '연결 도구 설치', [str(venv), '-m', 'pip', 'install', '-r', str(requirements)]
    yield '언어 실행 도구 설치', [*npm, 'ci', '--no-fund', '--no-audit']
    download = [str(venv), str(root / 'model/fetch_runtime.py')]
    yield '언어 모델 다운로드 및 확인', [*download, PRESETS[config['preset']]['pack']]
    if config['voice'] or config['discord_voice']:
        yield '음성 실행 도구 설치', [str(venv), '-m', 'pip', 'install', '-r', str(root / 'model/requirements-voice.txt')]
        yield '음성 모델 다운로드 및 확인', [*download, 'voice' if config['discord_voice'] else 'canora']
    yield '설치 도구 호환성 확인', [str(venv), '-m', 'pip', 'check']


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def discord_check(token):
    if not token or not re.fullmatch(r'[\w.-]{20,200}', token, re.ASCII):
        raise RuntimeError('Discord 개발자 포털의 봇 토큰을 입력해 주세요.')
    request = Request('https://discord.com/api/v10/users/@me', headers={'Authorization': 'Bot ' + token,
                       'User-Agent': 'NewLandTV NewAI dev (https://github.com/NewLandTV/NewAI, 1.2.0-dev)'})
    try:
        with build_opener(NoRedirect).open(request, timeout=7) as response:
            bot = json.loads(response.read(16_384))
        if bot.get('bot') is not True or not re.fullmatch(r'\d{15,25}', bot.get('id', '')):
            raise ValueError('not a bot')
        return bot['id']
    except HTTPError as error:
        if error.code in (401, 403):
            raise RuntimeError('봇 토큰을 확인하지 못했어요. 토큰을 다시 발급했다면 새 값을 입력해 주세요.') from None
        raise RuntimeError('디스코드에서 응답하지 않았어요. 잠시 뒤 다시 시도해 주세요.') from None
    except (URLError, OSError, ValueError, AttributeError):
        raise RuntimeError('디스코드에 연결하지 못했어요. 인터넷 연결과 토큰을 확인해 주세요.') from None


def discord_invite(app_id, voice=False):
    if not re.fullmatch(r'\d{15,25}', app_id):
        raise ValueError('Invalid Discord application ID')
    permissions = (1 << 10) | (1 << 11) | (1 << 16)
    if voice:
        permissions |= (1 << 20) | (1 << 21)
    return f'https://discord.com/oauth2/authorize?client_id={app_id}&scope=bot&permissions={permissions}'
