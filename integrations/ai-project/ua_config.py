"""Strict live workbench preferences. Drafts and secrets never enter the recovery copy."""
from copy import deepcopy
from hashlib import sha256
import json
import os
import re
from urllib.parse import urlsplit

from ua_setup import (CONFIG, DEFAULTS, LEGACY, MODEL_ID, OFFICIAL, PRESETS, model_settings,
                      normalize, provider_settings, vault_entry, write_json)


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


def endpoint(entry):
    """Returns the address and whether it is this computer, without opening anything."""
    try:
        url = entry['url'].rstrip('/')
        parts = urlsplit(url)
        if (not parts.hostname or parts.username is not None or parts.password is not None or
                parts.query or parts.fragment or parts.port == 0 or
                any(part in ('.', '..') for part in parts.path.split('/'))):
            raise ValueError()
        local = parts.hostname in ('localhost', '127.0.0.1', '::1')
        cloud = OFFICIAL.get(entry['type'])
        if cloud and (url != cloud or entry.get('skip_catalog')):
            raise ValueError()
        if not local and (parts.scheme != 'https' or not re.fullmatch(r'[a-zA-Z0-9.-]+', parts.hostname)):
            raise ValueError()
        return url, local
    except (KeyError, ValueError, TypeError):
        raise RuntimeError('제공자의 주소를 확인해 주세요. 주소에 키, 암호, 물음표는 넣지 마세요.') from None


def check_provider(name, entry):
    if provider_settings({name: entry}).get(name) != entry or not entry or not {'type', 'url'} <= entry.keys():
        raise RuntimeError('제공자 종류, 이름과 연결 주소를 확인해 주세요.')
    endpoint(entry)
    return entry


def check_model(choice, providers=None, *, preset=None):
    if model_settings(choice).get('provider', 'builtin') is None:
        raise RuntimeError('모델 이름과 실행 방식을 확인해 주세요.')
    name = choice.get('provider', 'builtin')
    id_ = choice.get('id', preset)
    if name == 'builtin':
        if id_ not in PRESETS or (choice.get('cpu_fallback') and choice.get('device') != 'cuda'):
            raise RuntimeError('내장 모델과 CPU·CUDA 선택을 확인해 주세요.')
    elif (not choice.keys() <= {'provider', 'id'} or not re.fullmatch(MODEL_ID, choice.get('id', ''), re.ASCII)):
        raise RuntimeError('제공자의 정확한 모델 이름을 입력해 주세요.')
    elif providers is not None:
        if name not in providers:
            raise RuntimeError('장면이나 에이전트에 지정한 모델 연결을 찾지 못했어요. 다시 골라 주세요.')
        if providers[name]['type'] == 'gemini' and not re.fullmatch(r'[a-zA-Z0-9][\w.-]{0,159}', id_, re.ASCII):
            raise RuntimeError('Gemini 목록의 모델 이름을 골라 주세요. 직접 입력할 땐 models/를 빼 주세요.')
    return choice


def validate(saved):
    if (not isinstance(saved, dict) or not saved.keys() <= DEFAULTS.keys() or
            any(type(value) is not type(DEFAULTS[key]) for key, value in saved.items())):
        raise RuntimeError('설정 항목의 형식을 확인해 주세요.')
    providers = saved.get('providers', {})
    if len(providers) > 24:
        raise RuntimeError('모델 연결은 24개까지 저장할 수 있어요.')
    for name, entry in providers.items():
        check_provider(name, entry)
    cleaned = normalize(saved)
    if any(value != cleaned[key] for key, value in saved.items()):
        raise RuntimeError('에이전트, 프리셋 또는 개인 설정 항목을 확인해 주세요.')
    check_model(cleaned['ua_model'], providers, preset=cleaned['preset'])
    for agent in cleaned['agents']:
        check_model(agent.get('model', {}), providers, preset=agent['preset'])
    return deepcopy(cleaned)


class ConfigFile:
    limit = 131_072

    def __init__(self, path=CONFIG, legacy=LEGACY):
        self.path = path
        self.recovery = path.with_name(path.stem + '.last-good.json')
        self.current = deepcopy(DEFAULTS)
        self.seen = None
        self.pending = None
        self.issue = ''
        self.keep_draft = False
        self.had_file = self.recovery.is_file()
        for fallback in (self.recovery, legacy):
            if fallback is not None:
                try:
                    raw, _ = self.read(fallback)
                    if raw is not None:
                        loaded = self.decode(raw)
                        self.current = validate(loaded) if fallback == self.recovery else validate(normalize(loaded))
                        break
                except (OSError, ValueError, RuntimeError, AttributeError):
                    continue
        self.poll(dirty=False)

    @classmethod
    def read(cls, path):
        try:
            with path.open('rb') as file:
                raw = file.read(cls.limit + 1)
        except FileNotFoundError:
            return None, ('missing',)
        return raw, ('file', sha256(raw).digest())

    @classmethod
    def decode(cls, raw):
        if len(raw) > cls.limit:
            raise ValueError('file too big')
        return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_pairs)

    def remember(self):
        try:
            write_json(self.current, self.recovery)
        except OSError:
            # In a read-only profile the validated copy still lives in this window.
            pass

    def poll(self, dirty):
        """Return whether the active values changed; callers then refresh the UI."""
        try:
            raw, marker = self.read(self.path)
        except OSError:
            raw, marker = None, ('unreadable',)
        if marker == self.seen:
            return False
        self.seen, self.pending = marker, None
        try:
            if raw is None:
                if self.had_file or marker[0] == 'unreadable':
                    raise RuntimeError('설정 파일을 읽을 수 없어요. 복원하거나 접근 권한을 확인해 주세요.')
                self.issue = ''
                return False
            self.had_file = True
            updated = validate(self.decode(raw))
        except (ValueError, RuntimeError) as error:
            self.issue = (str(error) if type(error) is RuntimeError else '설정 파일이 올바른 JSON 형식이 아니거나 너무 커요.')
            return False
        self.issue = ''
        if updated == self.current:
            self.keep_draft = False
            self.remember()
            return False
        if dirty or self.keep_draft:
            self.pending = updated
            return False
        self.current = updated
        self.remember()
        return True

    def accept_file(self):
        if self.pending is not None:
            self.current, self.pending = self.pending, None
            self.keep_draft = False
            self.remember()

    def keep_screen(self):
        if self.pending is not None:
            self.pending = None
            self.keep_draft = True

    def save(self, values):
        self.poll(dirty=True)
        if self.issue or self.pending is not None:
            raise RuntimeError('모델 연결 탭에서 파일 오류를 고치거나 적용할 설정을 먼저 골라 주세요.')
        checked = validate(values)

        def unchanged():
            if self.read(self.path)[1] != self.seen:
                self.poll(dirty=True)
                raise RuntimeError('저장하는 사이 설정 파일이 바뀌었어요. 모델 연결 탭에서 다시 확인해 주세요.')

        raw = write_json(checked, self.path, before_replace=unchanged)
        self.current, self.seen = checked, ('file', sha256(raw).digest())
        self.had_file, self.keep_draft = True, False
        self.remember()
        return deepcopy(checked)


class ModelKeys:
    """An endpoint change cannot silently reuse a typed or vaulted key from another endpoint."""
    def __init__(self):
        self.session = {}

    @staticmethod
    def identity(name, entry):
        url, _ = endpoint(entry)
        return 'model-' + sha256(f'{name}\n{entry["type"]}\n{url}'.encode('utf-8')).hexdigest()

    @staticmethod
    def checked(value):
        if not re.fullmatch(r'[\x21-\x7e]{1,4096}', value):
            raise RuntimeError('키를 다시 확인해 주세요. 공백 없이 입력해 주세요.')
        return value

    def remember(self, name, entry, value, *, keep=False):
        tag = self.identity(name, entry)
        value = self.checked(value)
        if keep:
            vault_entry(tag, value=value)
        self.session[tag] = value

    def forget(self, name, entry):
        tag = self.identity(name, entry)
        self.session.pop(tag, None)
        if os.name == 'nt' or os.sys.platform == 'darwin':
            vault_entry(tag, remove=True)

    def get(self, name, entry):
        tag = self.identity(name, entry)
        if tag in self.session:
            return self.session[tag]
        try:
            stored = vault_entry(tag)
        except RuntimeError:
            stored = ''
        return stored or os.environ.get(entry.get('key_env', ''), '') or None
