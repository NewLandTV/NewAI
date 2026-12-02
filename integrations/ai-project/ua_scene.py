"""Portable SMD documents contain intentions, never a device binding or a conversation."""
import re

from ua_config import ConfigFile, check_model
from ua_setup import write_json


EXAMPLE = {
    'schema': 1,
    'name': '유아의 공방',
    'virtual': {'enabled': True, 'description': '공방에서 블록 모형을 조립 중입니다.'},
    'model': {'provider': 'builtin', 'id': 'fast', 'device': 'cpu', 'cpu_fallback': False},
    'routing': {'microphone': False, 'speaker': False},
}
EXAMPLE_QUESTION = '유아, 가상 상황에서 지금 무엇을 하고 있나요?'


def scene_text(value, maximum, *, required=False):
    if (type(value) is not str or len(value) > maximum or (required and not value.strip()) or
            re.search(r'[\x00-\x1f\x7f\ud800-\udfff]|<\|', value)):
        raise RuntimeError('장면 이름이나 가상 상황에 한 줄의 일반 텍스트를 입력해 주세요.')


def validate_scene(scene):
    if (type(scene) is not dict or scene.keys() != EXAMPLE.keys() or
            type(scene['schema']) is not int or scene['schema'] != 1):
        raise RuntimeError('이 버전에서 열 수 있는 SMD 장면 파일이 아니에요.')
    scene_text(scene['name'], 64, required=True)
    virtual, routing, model = (scene[key] for key in ('virtual', 'routing', 'model'))
    if type(virtual) is not dict or virtual.keys() != {'enabled', 'description'} or type(virtual['enabled']) is not bool:
        raise RuntimeError('장면의 가상 상황 항목을 확인해 주세요.')
    scene_text(virtual['description'], 360, required=virtual['enabled'])
    if type(routing) is not dict or routing.keys() != {'microphone', 'speaker'} or any(type(value) is not bool for value in routing.values()):
        raise RuntimeError('장면에는 마이크·스피커 연결 여부만 저장할 수 있어요. 실제 장치를 고른 정보는 저장하지 않아요.')
    if type(model) is not dict or not {'provider', 'id'} <= model.keys():
        raise RuntimeError('장면에서 사용할 모델을 지정해 주세요.')
    check_model(model)
    return scene


def scene_path(path):
    if path.suffix.lower() != '.smd' or str(path).startswith(('\\\\', '//')):
        raise RuntimeError('이 컴퓨터의 .smd 파일을 선택해 주세요.')
    return path


def open_scene(path):
    try:
        with scene_path(path).open('rb') as file:
            raw = file.read(8193)
        if len(raw) > 8192:
            raise ValueError()
        return validate_scene(ConfigFile.decode(raw))
    except (OSError, ValueError, RecursionError):
        raise RuntimeError('장면 파일을 읽지 못했어요. 저장된 .smd 파일을 다시 골라 주세요.') from None


def save_scene(path, scene):
    write_json(validate_scene(scene), scene_path(path))
