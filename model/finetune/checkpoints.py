"""Completion marks for transformer training state that its owner may move to another computer."""
from hashlib import file_digest, sha256
import os
from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile

from . import dataset as data


INTERVAL = 25
KEEP = 3
RECIPE = 'run-spec.json'
MARK = 'resume-ready.json'
FILES = ('adapter_config.json', 'adapter_model.safetensors', 'optimizer.pt', 'scheduler.pt',
         'rng_state.pth', 'trainer_state.json')
CHECKPOINT = re.compile(r'checkpoint-([1-9][0-9]{0,9})')


def write_json(path, value):
    staged = NamedTemporaryFile(dir=path.parent, prefix='.newai-training-', delete=False)
    name = Path(staged.name)
    try:
        with staged:
            staged.write(data.json_bytes(value))
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


def digest(path):
    with path.open('rb') as handle:
        return file_digest(handle, 'sha256').hexdigest()


def recipe(root):
    raw = data.read_bytes(root / RECIPE)
    spec = data.decoded(raw)
    if (not isinstance(spec, dict) or spec.get('schema') != 'newai-finetune-run/2' or
            spec.get('resume_checkpoints') is not True):
        raise data.DatasetError('재개용 저장을 켜고 이 작업대에서 시작한 결과 폴더만 이어서 학습할 수 있어요.')
    if (root / 'completed.json').exists():
        raise data.DatasetError('이미 마친 학습이에요. 새 학습은 새로운 결과 폴더에서 시작해 주세요.')
    return spec, sha256(raw).hexdigest()


def seal(path, step, recipe_hash):
    # Trainer invokes on_save only after writing the adapter, optimizer, scheduler and RNG state.
    files = {name: digest(path / name) for name in FILES}
    write_json(path / MARK, dict(schema='newai-finetune-resume/1', step=step, recipe_sha256=recipe_hash, files=files))


def marked_files(path, step, recipe_hash):
    try:
        if path.is_symlink() or not path.is_dir() or (path / MARK).is_symlink():
            return None
        marker = data.decoded(data.read_bytes(path / MARK))
        if (not isinstance(marker, dict) or marker.get('schema') != 'newai-finetune-resume/1' or
                marker.get('step') != step or marker.get('recipe_sha256') != recipe_hash):
            return None
        files = marker.get('files')
        if not isinstance(files, dict) or set(files) != set(FILES):
            return None
        return files
    except (OSError, data.DatasetError):
        return None


def read_state(path, step):
    state = data.decoded(data.read_bytes(path / 'trainer_state.json'))
    if not isinstance(state, dict) or state.get('global_step') != step:
        return None
    best = state.get('best_global_step')
    if best is not None and (type(best) is not int or not 1 <= best <= step):
        return None
    return state


def state_checked(path, step, recipe_hash):
    files = marked_files(path, step, recipe_hash)
    if files is None:
        return None
    try:
        for name, expected in files.items():
            candidate = path / name
            if candidate.is_symlink() or not candidate.is_file() or digest(candidate) != expected:
                return None
        return read_state(path, step)
    except (OSError, data.DatasetError):
        return None


def candidates(root):
    return sorted(((int(match[1]), path) for path in root.iterdir() if (match := CHECKPOINT.fullmatch(path.name))),
                  reverse=True)


def latest(root, recipe_hash):
    for step, path in candidates(root):
        state = state_checked(path, step, recipe_hash)
        if state is None:
            continue
        best = state.get('best_global_step')
        if best is not None and best != step and state_checked(root / f'checkpoint-{best}', best, recipe_hash) is None:
            continue
        return path, state
    raise data.DatasetError('완전히 저장된 재개용 체크포인트를 찾지 못했어요. 결과 폴더 전체를 복사했는지 확인해 주세요.')


def trim(root, step, best, recipe_hash):
    # Rotate only once the current checkpoint is sealed. When a new best is found,
    # the newest older checkpoint can still need its own earlier best to resume.
    marked = [(old, path) for old, path in candidates(root) if old < step and marked_files(path, old, recipe_hash)]
    keep = {step, best} - {None}
    older = {old for old, _ in marked}
    for old, path in marked:
        try:
            if (path / 'trainer_state.json').is_symlink() or not (state := read_state(path, old)):
                continue
        except (OSError, data.DatasetError):
            continue
        needed = {old, state.get('best_global_step')} - {None}
        if needed <= (older | keep) and len(keep | needed) <= KEEP:
            keep.update(needed)
        if len(keep) == KEEP:
            break
    for old, path in marked:
        if old not in keep:
            shutil.rmtree(path)
