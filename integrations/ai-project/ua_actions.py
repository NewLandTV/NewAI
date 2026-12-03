"""The action model is a bounded, in-memory policy, not a prompt or command runner."""
from dataclasses import dataclass, field
import re
from threading import Lock
from time import monotonic, time
import unicodedata


LABELS = {'shake': '고개 좌우로 흔들기', 'spin': '회전 효과', 'rainbow': '무지개 효과'}
TERMS = {'!spin': 'spin', '!rainbow': 'rainbow'}
SOURCE = {'local': '로컬 대화', 'host': '진행자', 'viewer': '시청자', 'ua': '유아 발화'}
NOTES = {
    'idle': '아직 행동 요청이 없어요.', 'unknown': '지원하는 행동 요청을 찾지 못했어요.',
    'detected': '감지만 했어요. 동작 실행은 꺼져 있어요.',
    'offline': 'VTube Studio 연결이 준비되지 않아 대기에 넣지 않았어요.',
    'queued': '실행 차례를 기다리고 있어요.', 'review': '운영자 승인을 기다리고 있어요.',
    'merged': '같은 요청은 한 번의 동작으로 묶었어요.',
    'one': '이미 이 시청자의 요청이 대기 중이에요.',
    'busy': '지금은 다른 동작을 기다리는 중이에요. 잠깐 뒤에 다시 부탁해 주세요.',
    'expired': '오래 기다린 요청은 뒤늦게 실행하지 않았어요.', 'skipped': '선택한 요청을 건너뛰었어요.',
    'running': '동작 신호를 보내고 있어요.',
    'sent': 'VTube Studio가 신호를 받았어요. 실제 움직임은 모델 화면에서 확인해 주세요.',
    'unmapped': '이 동작에 연결할 입력이나 단축 동작이 없어요. 현재 모델의 설정을 확인해 주세요.',
    'rejected': 'VTube Studio가 동작을 받지 못했어요. 현재 모델과 동작 연결을 확인해 주세요.',
    'cleared': '연결이나 허용 상태가 바뀌어 기다리던 동작을 비웠어요.',
}

TARGET = r'(?:(?:유아(?:야|님)?|U\.A\.)[, ]+)?'
HEAD = r'(?:고개|머리)(?:를)? (?:좌우로 |양옆으로 )?(?:한 번 )?'
REQUEST = re.compile(TARGET + HEAD + r'(?:흔들어|저어)(?: ?(?:줘(?:요)?|주세요|줄래요|주실래요|봐(?:요)?))?[.!?]?', re.I)
SPOKEN = re.compile(r'(?:(?:그럼,?|유아는) )?' + HEAD + r'(?:흔들어 볼게요|흔들어 보겠습니다|흔들겠습니다)[.!]?')
HOTKEY_TYPES = {'TriggerAnimation', 'MoveModel', 'ToggleExpression'}
HOTKEY = re.compile(r'[A-Za-z0-9_-]{1,64}')
MODEL_ID = HOTKEY


def detect(text, *, spoken=False):
    if not isinstance(text, str) or not 1 <= len(text) <= 420:
        return None
    if any(unicodedata.category(ch).startswith('C') for ch in text):
        return None
    text = ' '.join(unicodedata.normalize('NFC', text).split())
    if spoken:
        return 'shake' if SPOKEN.fullmatch(text) else None
    if text.startswith('!ua '):
        text = text[4:].strip()
    return TERMS.get(text.lower()) or ('shake' if REQUEST.fullmatch(text) else None)


def clean_bindings(value):
    """Map only the two named effects, and pin each mapping to the selected model."""
    result = {}
    for kind in TERMS.values():
        row = value.get(kind) if isinstance(value, dict) else None
        if (isinstance(row, dict) and set(row) == {'model', 'key'} and
                isinstance(row['model'], str) and MODEL_ID.fullmatch(row['model']) and
                isinstance(row['key'], str) and HOTKEY.fullmatch(row['key'])):
            result[kind] = dict(row)
    return result


@dataclass
class Action:
    id: int
    kind: str
    source: str
    actor: tuple[str, str]
    expires: float
    approved: bool
    combined: int = 1
    viewers: set = field(default_factory=set)

    def public(self):
        return {'id': self.id, 'kind': self.kind, 'source': self.source,
                'approved': self.approved, 'combined': self.combined}


class ActionQueue:
    def __init__(self, *, clock=monotonic, wall=time, lifetime=18., capacity=5):
        self.clock, self.wall = clock, wall
        self.lifetime, self.capacity = lifetime, capacity
        self.lock = Lock()
        self.detecting = self.executing = self.connected = False
        self.automatic, self.bindings = frozenset(), {}
        self.pending, self.served = [], {}
        self.active = None
        self.serial = self.seen = self.floor_ms = 0
        self.next_at = 0.
        self.note = ('idle', '', '')

    def _clear(self):
        had_action = bool(self.pending or self.active)
        self.pending.clear()
        self.active = None
        self.served.clear()
        self.next_at = 0.
        self.floor_ms = int(self.wall() * 1000)
        if had_action:
            self.note = ('cleared', '', '')

    def configure(self, detecting, executing, automatic=(), bindings=None):
        detector = detecting is True
        exec_ = detector and executing is True
        auto = frozenset(kind for kind in automatic if isinstance(kind, str) and kind in LABELS) if exec_ else frozenset()
        mappings = clean_bindings(bindings)
        with self.lock:
            if (detector, exec_, auto, mappings) != (self.detecting, self.executing, self.automatic, self.bindings):
                self._clear()
                self.detecting, self.executing, self.automatic, self.bindings = detector, exec_, auto, mappings

    def connection(self, ready, *, changed=False):
        with self.lock:
            if self.connected != ready or changed:
                self._clear()
                if self.connected:
                    # Disconnects and model swaps require a new operator opt-in, not just a fresh queue.
                    self.executing, self.automatic = False, frozenset()
                self.connected = ready

    def _expire(self, now):
        expired = [row for row in self.pending if row.expires <= now]
        if expired:
            self.pending[:] = [row for row in self.pending if row.expires > now]
            row = expired[-1]
            self.note = ('expired', row.kind, row.source)
        self.served = {key: at for key, at in self.served.items() if now - at < self.lifetime}

    def offer(self, text, source, actor='', *, stamp=None):
        if source not in SOURCE:
            return False
        with self.lock:
            if not self.detecting:
                return False
            if not (kind := detect(text, spoken=source == 'ua')):
                if source in ('local', 'host'):
                    self.note = ('unknown', '', source)
                return False
            if source == 'viewer' and (type(stamp) is not int or stamp <= self.floor_ms):
                return True  # Never replay an old gesture as a new, potentially auto-shared !ua question.
            now = self.clock()
            actor = (source, actor[:80] if isinstance(actor, str) else '')
            self._expire(now)
            self.seen += 1
            open_actions = [row for row in [*self.pending, self.active] if row]
            prev = next((row for row in open_actions if actor in row.viewers), None)
            # Merge only requests with the same authority. A spoken proposal must never become viewer auto-output.
            same = next((row for row in open_actions if row.kind == kind and row.source == source), None)
            if not self.executing:
                note = 'detected'
            elif not self.connected:
                note = 'offline'
            elif source == 'viewer' and prev and prev.kind != kind:
                note = 'one'
            elif source == 'viewer' and same and actor not in same.viewers and len(same.viewers) >= 64:
                note = 'busy'
            elif same:
                if source == 'viewer':
                    same.viewers.add(actor)
                same.combined = min(999, same.combined + 1)
                note = 'merged'
            elif len(self.pending) >= self.capacity:
                note = 'busy'
            else:
                self.serial += 1
                allowed = source == 'viewer' and kind in self.automatic
                viewers = {actor} if source == 'viewer' else set()
                self.pending.append(Action(self.serial, kind, source, actor, now + self.lifetime, allowed, viewers=viewers))
                note = 'queued' if allowed else 'review'
            self.note = (note, kind, source)
            return True

    def decide(self, id_, approve):
        with self.lock:
            self._expire(self.clock())
            for row in self.pending:
                if row.id == id_:
                    if approve:
                        row.approved = True
                    else:
                        self.pending.remove(row)
                    self.note = ('queued' if approve else 'skipped', row.kind, row.source)
                    return

    def take(self):
        with self.lock:
            now = self.clock()
            self._expire(now)
            if not (self.connected and self.executing) or self.active or now < self.next_at:
                return None
            ready = [row for row in self.pending if row.approved]
            if not ready:
                return None
            row = self.active = min(ready, key=lambda item: (self.served.get(item.actor, float('-inf')), item.id))
            self.served[row.actor] = now
            self.pending.remove(row)
            self.note = ('running', row.kind, row.source)
            return row

    def current(self, row):
        with self.lock:
            return self.active is row

    def binding(self, kind):
        with self.lock:
            return self.bindings.get(kind)

    def finish(self, row, note):
        with self.lock:
            if self.active is row:
                self.active = None
                # Give the model and the operator more time to follow the output during a burst.
                self.next_at = self.clock() + (3.0 if len(self.pending) >= 3 or row.combined >= 5 else 1.4)
                self.note = (note, row.kind, row.source)

    def snapshot(self):
        with self.lock:
            self._expire(self.clock())
            code, kind, source = self.note
            return {'connected': self.connected, 'seen': self.seen, 'code': code, 'kind': kind, 'source': source,
                    'active': self.active.public() if self.active else None, 'pending': [row.public() for row in self.pending]}
