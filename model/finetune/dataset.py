"""Reviewed text only: source-level splits, local project files and checked exports."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import unicodedata
from uuid import uuid4


SPLITS = ('train', 'dev', 'holdout')
SPLIT_NAMES = {'train': '학습', 'dev': '검증', 'holdout': '보류 평가'}
MAX_ROWS, MAX_PAIRS, MAX_TEXT, MAX_BYTES = 1000, 8, 1500, 16 * 1024**2
SOURCE = re.compile(r'[vms]:[0-9a-f]{64}')
RECORD = re.compile(r'[0-9a-f]{32}')
PRIVATE = re.compile(r'https?://|www\.|\b[\w.+%-]+@[\w-]+(?:\.[\w-]+)+\b|(?<!\w)@\w+|'
                     r'(?<!\d)(?:0\d{1,2}|\+82[\s.-]?\d{1,2})[\s.-]?\d{3,4}[\s.-]?\d{4}(?!\d)|'
                     r'(?<!\d)\d{6}\s*-\s*[1-8]\d{6}(?!\d)|\b(?:gh[oprsu]_|sk-|Bearer\s+)[\w-]{8,}', re.I)
MARKER = re.compile(r'<\s*/?\s*(?:think|tool_call|tool_response)\b|<\|[^<>\n]*\|>|\[/?INST\]', re.I)


class DatasetError(ValueError):
    pass


def key(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold() if c.isalnum())


def source_key(kind, label):
    identity = ' '.join(unicodedata.normalize('NFKC', label).casefold().split())
    if kind not in ('v', 'm', 's') or not key(identity) or len(identity) > 120 or PRIVATE.search(identity):
        raise DatasetError('출처 묶음에 연락처나 링크 대신 120자 이하의 구분 이름을 넣어 주세요.')
    return f'{kind}:' + sha256(identity.encode('utf-8')).hexdigest()


def clean(text, limit=MAX_TEXT):
    if not isinstance(text, str):
        raise DatasetError('질문과 답은 글로 입력해 주세요.')
    text = unicodedata.normalize('NFC', ''.join(c for c in text if not unicodedata.category(c).startswith('C')
                                              or c in '\n\t\r'))
    text = '\n'.join(' '.join(line.split()) for line in text.splitlines()).strip()
    if not key(text) or len(text) > limit:
        raise DatasetError(f'내용을 비우지 말고 {limit:,}자 이하로 입력해 주세요.')
    check = unicodedata.normalize('NFKC', text)
    if PRIVATE.search(check):
        raise DatasetError('연락처·계정·링크로 보이는 부분이 있어요. 지우거나 일반적인 표현으로 바꿔 주세요.')
    if MARKER.search(check):
        raise DatasetError('모델의 역할 표식이나 내부 생각을 제외하고 실제 문장만 남겨 주세요.')
    return text


@dataclass(frozen=True)
class Row:
    id: str
    origin: str
    group: str
    split: str
    pairs: tuple[tuple[str, str], ...]

    def as_dict(self):
        messages = [dict(role=role, content=text) for pair in self.pairs for role, text in zip(('user', 'assistant'), pair)]
        return dict(id=self.id, origin=self.origin, group=self.group, split=self.split, messages=messages)


def reviewed(origin, group, split, pairs, *, row_id=None):
    if (not isinstance(origin, str) or not SOURCE.fullmatch(origin) or origin.startswith('s:') or
            not isinstance(group, str) or not SOURCE.fullmatch(group) or split not in SPLITS):
        raise DatasetError('출처 묶음과 자료 구분을 확인해 주세요.')
    if not 1 <= len(pairs) <= MAX_PAIRS:
        raise DatasetError(f'한 묶음에는 완성된 문답을 1~{MAX_PAIRS}쌍 넣어 주세요.')
    normalized = tuple((clean(question), clean(answer)) for question, answer in pairs)
    row_id = uuid4().hex if row_id is None else row_id
    if not isinstance(row_id, str) or not RECORD.fullmatch(row_id):
        raise DatasetError('작업 파일의 문답 표시가 올바르지 않아요.')
    return Row(row_id, origin, group, split, normalized)


def decode_row(data):
    if not isinstance(data, dict) or set(data) != {'id', 'origin', 'group', 'split', 'messages'}:
        raise DatasetError('작업 자료의 문답 형식이 올바르지 않아요.')
    messages = data['messages']
    if (not isinstance(messages, list) or not 2 <= len(messages) <= 2 * MAX_PAIRS or len(messages) % 2 or
            any(not isinstance(item, dict) or set(item) != {'role', 'content'} or
                item['role'] != ('assistant' if i % 2 else 'user') for i, item in enumerate(messages))):
        raise DatasetError('질문과 답의 순서가 맞지 않는 자료가 있어요.')
    return reviewed(data['origin'], data['group'], data['split'],
                    [(q['content'], a['content']) for q, a in zip(messages[::2], messages[1::2])], row_id=data['id'])


def checked(rows):
    if len(rows) > MAX_ROWS:
        raise DatasetError(f'한 작업 파일에는 최대 {MAX_ROWS:,}묶음을 저장할 수 있어요.')
    identifiers, duplicates = set(), set()
    origins, partitions, prompts = {}, {}, {}
    for row in rows:
        if row.id in identifiers:
            raise DatasetError('작업 자료에 같은 문답 표시가 두 번 들어 있어요.')
        identifiers.add(row.id)
        if origins.setdefault(row.origin, row.group) != row.group:
            raise DatasetError('같은 원본은 하나의 출처 묶음으로 유지해 주세요.')
        if partitions.setdefault(row.group, row.split) != row.split:
            raise DatasetError('같은 출처 묶음은 학습·검증·보류 중 한 곳에만 둘 수 있어요.')
        fingerprint = tuple((key(q), key(a)) for q, a in row.pairs)
        if fingerprint in duplicates:
            raise DatasetError('같은 문답 묶음이 이미 있어요.')
        duplicates.add(fingerprint)
        for question, _ in fingerprint:
            if prompts.setdefault(question, row.split) != row.split:
                raise DatasetError('같은 질문이 다른 자료 구분에 있어요. 어느 한쪽에만 남겨 주세요.')
    return tuple(rows)


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')


def bounded(raw):
    if len(raw) > MAX_BYTES:
        raise DatasetError('작업 파일이 너무 커요. 16MB 이하의 작업으로 나눠 주세요.')
    return raw


def read_bytes(path):
    if not path.is_file():
        raise DatasetError('작업 자료에 필요한 파일이 없어요. 작업대에서 저장한 자료를 선택해 주세요.')
    with path.open('rb') as file:
        return bounded(file.read(MAX_BYTES + 1))


def decoded(raw):
    try:
        return json.loads(raw.decode('utf-8-sig'))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise DatasetError('UTF-8로 저장된 올바른 NewAI 작업 자료인지 확인해 주세요.') from error


def save_project(path, rows):
    data = bounded(json_bytes(dict(schema='newai-finetune-project/1', rows=[r.as_dict() for r in checked(rows)])))
    file = NamedTemporaryFile(dir=path.parent, prefix='.newai-project-', delete=False)
    staged = Path(file.name)
    try:
        with file:
            file.write(data)
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def load_project(path):
    data = decoded(read_bytes(path))
    if (not isinstance(data, dict) or data.get('schema') != 'newai-finetune-project/1' or
            not isinstance(data.get('rows'), list) or len(data['rows']) > MAX_ROWS):
        raise DatasetError('NewAI에서 저장한 작업 파일을 선택해 주세요.')
    return checked([decode_row(row) for row in data['rows']])


def export_bundle(folder, rows, *, n1=False):
    rows = checked(rows)
    if not rows:
        raise DatasetError('먼저 검수한 문답을 하나 이상 추가해 주세요.')
    files, partitions = {}, {}
    for split in SPLITS:
        subset = [row for row in rows if row.split == split]
        name = split + '.jsonl'
        data = files[name] = bounded(b''.join(json_bytes(row.as_dict()) for row in subset))
        partitions[split] = dict(rows=len(subset), sha256=sha256(data).hexdigest())
    if n1:
        files['n1_train.jsonl'] = bounded(b''.join(json_bytes(dict(user=row.pairs[0][0], assistant=row.pairs[0][1]))
                                                 for row in rows if row.split == 'train' and len(row.pairs) == 1))
    files['manifest.json'] = json_bytes(dict(schema='newai-finetune-dataset/1', splits=partitions,
                                            n1_train_is_alternative=n1))
    folder.mkdir(exist_ok=False)
    written = []
    try:
        for name, data in files.items():
            path = folder / name
            with path.open('xb') as file:
                written.append(path)
                file.write(data)
    except OSError:
        for path in written:
            path.unlink(missing_ok=True)
        try:
            folder.rmdir()
        except OSError:
            pass
        raise
    return partitions


def load_bundle(folder):
    manifest_bytes = read_bytes(folder / 'manifest.json')
    manifest = decoded(manifest_bytes)
    if not isinstance(manifest, dict) or manifest.get('schema') != 'newai-finetune-dataset/1':
        raise DatasetError('NewAI에서 내보낸 데이터셋 폴더를 선택해 주세요.')
    partitions = manifest.get('splits')
    if not isinstance(partitions, dict) or set(partitions) != set(SPLITS):
        raise DatasetError('내보낸 자료의 학습·검증·보류 구분을 확인해 주세요.')
    result = {}
    for split in SPLITS:
        raw = read_bytes(folder / (split + '.jsonl'))
        info = partitions[split]
        if not isinstance(info, dict) or sha256(raw).hexdigest() != info.get('sha256'):
            raise DatasetError('내보낸 뒤 자료가 바뀌었어요. 작업대에서 다시 내보내 주세요.')
        lines = raw.splitlines()
        if type(info.get('rows')) is not int or len(lines) != info['rows'] or len(lines) > MAX_ROWS:
            raise DatasetError('내보낸 자료의 문답 수가 맞지 않아요.')
        result[split] = tuple(decode_row(decoded(line)) for line in lines)
        if any(row.split != split for row in result[split]):
            raise DatasetError('문답 파일의 구분이 내용과 맞지 않아요.')
    checked([row for rows in result.values() for row in rows])
    return result, sha256(manifest_bytes).hexdigest()
