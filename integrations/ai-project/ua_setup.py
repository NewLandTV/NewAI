"""Local setup helpers; machine preferences and credentials are deliberately separate."""
import json
import os
from pathlib import Path
from hashlib import sha256
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ua_desktop_runtime import runtime_root, user_home

ROOT = runtime_root()
HERE = ROOT / 'integrations' / 'ai-project'
PRESETS = json.loads((ROOT / 'model/ua-presets.json').read_text(encoding='utf-8'))
HOME = user_home()
ROOT_KEY = sha256(os.fsencode(os.path.normcase(str(ROOT)))).hexdigest()[:16]
LEGACY = HOME / 'studio-dev.json'
CONFIG = HOME / 'workbench.json'
TICKET = HOME / f'workbench-{ROOT_KEY}.session'
DEFAULTS = {'preset': 'quality', 'ai_project': '', 'obs': False, 'obs_port': '4455', 'obs_source': 'Answer Text',
            'voice': False, 'discord_voice': False, 'vts': False, 'vts_port': '8001', 'vts_idle': 'normal', 'debug': False,
             'python': '', 'node': '', 'native': False, 'agents': [], 'discord_agent': 'ua', 'ai_agent': 'ua', 'broadcast_agent': 'ua',
             'providers': {}, 'ua_model': {}, 'action_bindings': {}}
SECRETS = {'obs': 'NEWAI_OBS_PASSWORD', 'discord': 'DISCORD_BOT_TOKEN'}
MODEL_KEY = r'NEWAI_MODEL_KEY_[A-Z0-9_]{1,48}'
PROVIDER_ID = r'[a-z][a-z0-9_-]{0,31}'
MODEL_ID = r'[\w.][\w./:@-]{0,159}'
OFFICIAL = {'openai': 'https://api.openai.com/v1', 'gemini': 'https://generativelanguage.googleapis.com/v1beta'}
PROVIDER_FIELDS = {'type': (str, r'ollama|openai-compatible|openai|gemini'),
                   'url': (str, r'https?://[\w.:\[\]-]+(?:/[\w./-]*)?'), 'label': (str, r'[^\x00-\x1f\x7f]{1,48}'),
                   'key_env': (str, MODEL_KEY), 'allow_remote': (bool, None), 'skip_catalog': (bool, None)}


def model_settings(value):
    fields = {'provider': (str, PROVIDER_ID), 'id': (str, MODEL_ID),
              'device': (str, r'cpu|cuda'), 'cpu_fallback': (bool, None)}
    if not isinstance(value, dict) or not value.keys() <= fields.keys():
        return {'provider': None}
    for key, val in value.items():
        kind, pattern = fields[key]
        if type(val) is not kind or (pattern and not re.fullmatch(pattern, val, re.ASCII)):
            return {'provider': None}
    return dict(value)


def provider_settings(providers):
    result = {}
    for name, entry in list(providers.items())[:24]:
        if not re.fullmatch(PROVIDER_ID, name) or name == 'builtin':
            continue
        result[name] = {}
        if not isinstance(entry, dict) or not entry.keys() <= PROVIDER_FIELDS.keys():
            continue
        if not all(type(val) is PROVIDER_FIELDS[key][0] and (not PROVIDER_FIELDS[key][1] or
                   (len(val) <= 300 and re.fullmatch(PROVIDER_FIELDS[key][1], val, re.ASCII))) for key, val in entry.items()):
            continue
        result[name] = dict(entry)
    return result


def read_config(path=CONFIG):
    if path == CONFIG and not path.exists():
        path = LEGACY
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    return normalize(saved)


def normalize(saved):
    from ua_actions import clean_bindings

    config = {key: saved[key] if type(saved.get(key)) is type(default) else default for key, default in DEFAULTS.items()}
    config['ua_model'] = model_settings(saved.get('ua_model', {}))
    config['providers'] = provider_settings(config['providers'])
    config['action_bindings'] = clean_bindings(config['action_bindings'])
    if config['preset'] not in PRESETS:
        config['preset'] = DEFAULTS['preset']
    if config['vts_idle'] not in ('off', 'soft', 'normal'):
        config['vts_idle'] = DEFAULTS['vts_idle']
    ids = {'ua'}
    agents = []
    for agent in config['agents'][:24]:
        if not isinstance(agent, dict):
            continue
        id_, preset, name, instructions, voice = (agent.get(key) for key in ('id', 'preset', 'name', 'instructions', 'voice'))
        if (not isinstance(id_, str) or not re.fullmatch('[a-f0-9]{32}', id_) or id_ in ids or
                not isinstance(preset, str) or preset not in PRESETS or not isinstance(name, str) or not name.strip() or
                not isinstance(instructions, str) or type(voice) is not bool):
            continue
        ids.add(id_)
        agents.append(dict(id=id_, preset=preset, name=name.strip()[:48], instructions=instructions.strip()[:500], voice=voice))
        if 'model' in agent:
            agents[-1]['model'] = model_settings(agent['model'])
    config['agents'] = agents
    for key in ('discord_agent', 'ai_agent', 'broadcast_agent'):
        if config[key] not in ids:
            config[key] = 'ua'
    return config


def write_config(config, path=CONFIG):
    write_json(normalize(config), path)


def write_json(payload, path, *, before_replace=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        tmp = Path(file.name)
        try:
            file.write(content)
        except BaseException:
            file.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        if before_replace is not None:
            before_replace()
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return content


def vault():
    if os.name == 'nt':
        from keyring.backends.Windows import WinVaultKeyring
        return WinVaultKeyring()
    if sys.platform == 'darwin':
        from keyring.backends.macOS import Keyring
        return Keyring()
    raise RuntimeError('이 환경에서는 비밀값을 저장하지 않아요. 이번 실행에서만 입력해 주세요.')


def credential(kind, *, value=None, remove=False):
    return vault_entry(SECRETS[kind], value=value, remove=remove)


def vault_entry(name, *, value=None, remove=False):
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


def runtime_python(root=ROOT, selected=''):
    folder = '.venv-' + sha256(os.fsencode(selected)).hexdigest()[:12] if selected else '.venv'
    return root / folder / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def runtime_env(config, *, root=ROOT):
    allowed = {'PATH', 'SYSTEMROOT', 'WINDIR', 'HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP',
               'LANG', 'LC_ALL', 'DISPLAY', 'XDG_RUNTIME_DIR', 'PULSE_SERVER', 'LD_LIBRARY_PATH', 'DYLD_LIBRARY_PATH',
               'TERM', 'COMSPEC', 'PATHEXT', 'NEWAI_MODEL_ROOT', 'VIRTUAL_ENV'}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    path_key = next((key for key in env if key.upper() == 'PATH'), 'PATH')
    if sys.platform == 'darwin':  # Finder does not read the user's interactive shell PATH.
        env[path_key] = os.pathsep.join(filter(None, (env.get(path_key), '/opt/homebrew/bin', '/usr/local/bin')))
    env.update(NEWAI_ROOT=str(root), NEWAI_PYTHON=str(runtime_python(root, config.get('python', ''))), NEWAI_ENGINE='ua',
               NEWAI_UA_PRESET=config['preset'], NEWAI_LOG='debug' if config['debug'] else 'off',
               NEWAI_VOICE='1' if config['discord_voice'] else '0', NEWAI_OBS_PORT=config['obs_port'],
               NEWAI_OBS_SOURCE=config['obs_source'], NEWAI_VTS_PORT=config['vts_port'],
               NEWAI_VTS_IDLE=config['vts_idle'], PYTHONIOENCODING='utf-8')
    if config.get('native'):
        env['NEWAI_NATIVE'] = '1'
    return env


def service_env(config, *, root=ROOT):
    env = runtime_env(config, root=root)
    for provider in config.get('providers', {}).values():
        key = provider.get('key_env', '')
        if re.fullmatch(MODEL_KEY, key) and key in os.environ:
            env[key] = os.environ[key]
    if 'CUDA_VISIBLE_DEVICES' in os.environ:
        env['CUDA_VISIBLE_DEVICES'] = os.environ['CUDA_VISIBLE_DEVICES']
    return env


def builtin_presets(config):
    pairs = [(config['preset'], config.get('ua_model', {})),
             *((agent['preset'], agent.get('model', {})) for agent in config['agents'])]
    return tuple(dict.fromkeys(model.get('id', preset) for preset, model in pairs
                               if model.get('provider', 'builtin') == 'builtin' and model.get('id', preset) in PRESETS))


def available_node(selected=''):
    if selected and not Path(selected).is_absolute():
        raise RuntimeError('파일 선택으로 Node.js 실행 파일의 전체 위치를 지정해 주세요.')
    portable = HOME / 'tools' / 'node' / 'node.exe'
    if os.name == 'nt':
        defaults = (portable, Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'nodejs/node.exe')
    elif sys.platform == 'darwin':
        defaults = (Path('/opt/homebrew/bin/node'), Path('/usr/local/bin/node'))
    else:
        defaults = ()
    candidates = (selected,) if selected else (shutil.which('node'), *(str(p) for p in defaults if p.is_file()))
    for node in filter(None, candidates):
        try:
            check = subprocess.run([node, '--version'], capture_output=True, text=True, timeout=5)
            if not check.returncode and re.fullmatch(r'v24\.\d+\.\d+', check.stdout.strip()):
                return node
        except (OSError, subprocess.SubprocessError):
            continue
    raise RuntimeError('호환되는 Node.js 24를 찾지 못했어요. 실행 파일을 선택하거나 공식 배포본을 준비해 주세요.')


def available_python(selected=''):
    if selected and not Path(selected).is_absolute():
        raise RuntimeError('파일 선택으로 Python 실행 파일의 전체 위치를 지정해 주세요.')
    if selected:
        commands = [[selected]]
    else:
        commands = [] if getattr(sys, 'frozen', False) else [[sys.executable]]
        if os.name == 'nt':
            local = Path(os.environ.get('LOCALAPPDATA', Path.home()))
            commands.append([str(local / 'Programs/Python/Python311/python.exe')])
            if launcher := shutil.which('py'):
                commands.append([launcher, '-3.11'])
        if sys.platform == 'darwin':
            commands += [[path] for path in ('/Library/Frameworks/Python.framework/Versions/3.11/bin/python3.11',
                                              '/opt/homebrew/bin/python3.11', '/usr/local/bin/python3.11')]
        commands += [[tool] for name in ('python3.11', 'python3', 'python') if (tool := shutil.which(name))]
    for command in commands:
        try:
            check = subprocess.run([*command, '-c', 'import sys, struct; print(f"{sys.version_info.major}.{sys.version_info.minor} {8*struct.calcsize(\'P\')}"); print(sys.executable)'],
                                   capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            continue
        rows = check.stdout.strip().splitlines()
        if not check.returncode and len(rows) == 2 and rows[0] == '3.11 64' and Path(rows[1]).is_absolute():
            return rows[1]
    raise RuntimeError('Python 3.11 64비트 실행 파일을 선택해 주세요.')


def prepare_steps(config, *, root=ROOT, node=None, scene_presets=None, scene_voice=False):
    node = node or available_node(config.get('node', ''))
    python = available_python(config.get('python', ''))
    venv = runtime_python(root, config.get('python', ''))
    if not venv.is_file():
        yield '전용 실행 환경 만들기', [python, '-m', 'venv', str(venv.parent.parent)]
    if os.name == 'nt':
        npm_cli = Path(node).parent / 'node_modules/npm/bin/npm-cli.js'
        if not npm_cli.is_file():
            raise RuntimeError('공식 Node.js 설치에서 npm을 포함해 설치해 주세요.')
        npm = [node, str(npm_cli)]
    else:
        npm_exe = Path(node).parent / 'npm'
        if not npm_exe.is_file():
            raise RuntimeError('Node.js와 npm을 함께 설치해 주세요.')
        npm = [node, str(npm_exe.resolve())]
    requirements = root / 'integrations/ai-project/requirements-dev.txt'
    yield '연결 도구 설치', [str(venv), '-m', 'pip', 'install', '-r', str(requirements)]
    yield '언어 실행 도구 설치', [*npm, 'ci', '--no-fund', '--no-audit']
    download = [str(venv), str(root / 'model/fetch_runtime.py')]
    for preset in builtin_presets(config) if scene_presets is None else scene_presets:
        yield f'{PRESETS[preset]["label"]} 다운로드 및 확인', [*download, PRESETS[preset]['pack']]
    if scene_voice if scene_presets is not None else (config['voice'] or config['discord_voice']):
        yield '음성 실행 도구 설치', [str(venv), '-m', 'pip', 'install', '-r', str(root / 'model/requirements-voice.txt')]
        yield '음성 모델 다운로드 및 확인', [*download, 'voice']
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
