"""Optional console director: one active turn, bounded inputs, no default recording."""
from collections import deque
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from threading import Condition, Event, Thread
from time import monotonic, time
import unicodedata
from uuid import uuid4

from newai_ua_bridge import worker_environment
from ua_moderation import permits


SOURCES = {'viewer': '시청자', 'host': '진행자', 'mic': '진행자 마이크', 'idle': '무입력 주제'}
IDENTIFIERS = re.compile(r'[@]|(?:https?://|www\.)|(?:\d[ .()+-]*){7,}|\b(?:sk-|ghp_|gho_|Bearer\s+)', re.I)
UNOBSERVED = re.compile(r'봤어요|보였어요|보고 있어요|화면에 (?:보|있|나)|감지했어요|확인했어요|조작했어요|(?:지금|방금).{0,24}(?:했어요|하고 있어요)|시청자\s*\d+\s*명|(?:OBS|게임).{0,20}(?:켰어요|껐어요|바꿨어요)', re.I)


def clean(raw):
    return ' '.join(''.join(char for char in raw if not unicodedata.category(char).startswith('C')
                            or char in '\n\r\t').split())


def signature(text):
    return ''.join(char for char in unicodedata.normalize('NFKC', text).casefold() if char.isalnum())


def grounded(text, source):
    return bool(text and not UNOBSERVED.search(text) and
                (source != 'idle' or re.fullmatch(r'[^.!?。！？\n]{4,160}[?？]', text)))


@dataclass
class Turn:
    source: str
    text: str
    synthetic: bool = False
    cancel: Event = field(default_factory=Event)
    reference: str = field(default_factory=lambda: uuid4().hex)
    retry: bool = False


class Schedule:
    def __init__(self, topics=(), *, idle_seconds=45, output_gap=8, clock=monotonic):
        self.topics, self.idle_seconds, self.gap, self.clock = tuple(topics), idle_seconds, output_gap, clock
        self.wake = Condition()
        self.next_idle, self.next_output = clock() + idle_seconds, clock()
        self.host = self.viewer = self.active = self.decision = None
        self.stopped = self.review = False
        self.idle_count = self.topic_index = 0
        self.recent_input, self.recent_output = deque(maxlen=8), deque(maxlen=8)

    def offer(self, source, text='', *, synthetic=False, retry=False):
        text = clean(text)[:300]
        with self.wake:
            if self.stopped or source not in ('viewer', 'host', 'mic') or (source != 'mic' and not signature(text)):
                return
            if source == 'viewer':
                key = signature(text)
                if (not synthetic and key in self.recent_input) or (self.viewer and key == signature(self.viewer.text)):
                    return
                self.viewer = Turn(source, text, synthetic, retry=retry)
            else:
                if source == 'mic' and self.active and self.active.source == 'mic':
                    return
                self.host = Turn(source, text, synthetic, retry=retry)
            self.next_idle, self.idle_count = self.clock() + self.idle_seconds, 0
            if self.active and self.active.source == 'idle':
                self.active.cancel.set()
            self.wake.notify_all()
            return self.viewer if source == 'viewer' else self.host

    def pick(self):
        with self.wake:
            if self.stopped or self.active or self.clock() < self.next_output:
                return None
            if self.host:
                self.active, self.host = self.host, None
            elif self.viewer:
                self.active, self.viewer = self.viewer, None
                self.recent_input.append(signature(self.active.text))
            elif self.topics and self.idle_count < 2 and self.clock() >= self.next_idle:
                self.active = Turn('idle', self.topics[self.topic_index % len(self.topics)], True)
                self.topic_index += 1
                self.idle_count += 1
            return self.active

    def begin_review(self, turn):
        with self.wake:
            if turn.cancel.is_set():
                return False
            self.review, self.decision = True, None
            return True

    def choose(self, action, reference=None):
        with self.wake:
            if (self.review and self.decision is None and not self.active.cancel.is_set() and
                    (reference is None or reference == self.active.reference)):
                self.decision = action
                if action == 'reject':
                    self.active.cancel.set()
                self.wake.notify_all()

    def await_review(self, turn, seconds=45):
        with self.wake:
            try:
                self.wake.wait_for(lambda: self.decision is not None or turn.cancel.is_set(), seconds)
                return self.decision if not turn.cancel.is_set() else None
            finally:
                self.review = False

    def finish(self, text=''):
        with self.wake:
            self.active = self.decision = None
            self.review = False
            now = self.clock()
            self.next_idle = max(self.next_idle, now + self.idle_seconds)
            if text:
                self.recent_output.append(signature(text))
                self.next_output = now + self.gap

    def stop(self):
        with self.wake:
            self.stopped = True
            self.host = self.viewer = None
            if self.active:
                self.active.cancel.set()
            self.wake.notify_all()

    def cancel_current(self):
        with self.wake:
            self.host = None
            if self.viewer and self.viewer.synthetic:
                self.viewer = None
            if self.active:
                self.active.cancel.set()
            if self.review and self.decision is None:
                self.decision = 'cancel'
            self.wake.notify_all()


def mic_command(executable, device):
    if not device or len(device) > 160 or device.startswith('-') or any(ord(char) < 32 for char in device):
        raise RuntimeError('녹음할 마이크 장치 이름이나 번호를 지정해 주세요.')
    if sys.platform == 'win32':
        source = ['-f', 'dshow', '-i', 'audio=' + device]
    elif sys.platform == 'darwin' and re.fullmatch(r'\d{1,2}', device):
        source = ['-f', 'avfoundation', '-i', ':' + device]
    elif sys.platform.startswith('linux'):
        source = ['-f', 'pulse', '-i', device]
    else:
        raise RuntimeError('이 환경의 마이크 장치를 선택하지 못했어요.')
    return [executable, '-nostdin', '-hide_banner', '-loglevel', 'error', *source,
            '-t', '5', '-ac', '2', '-ar', '48000', '-f', 's16le', 'pipe:1']


def record(command, cancel):
    if cancel.is_set():
        raise InterruptedError()
    allowed = {'XDG_RUNTIME_DIR', 'PULSE_SERVER', 'DISPLAY', 'DBUS_SESSION_BUS_ADDRESS'}
    env = worker_environment() | {key: value for key, value in os.environ.items() if key in allowed}
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=env) as proc:
        deadline = monotonic() + 10
        try:
            while not cancel.is_set() and monotonic() < deadline:
                try:
                    pcm, _ = proc.communicate(timeout=.1)
                    if proc.returncode or not pcm or len(pcm) > 960_000 or len(pcm) % 4:
                        raise RuntimeError('마이크에서 쓸 수 있는 음성을 받지 못했어요.')
                    if cancel.is_set():
                        raise InterruptedError()
                    return pcm
                except subprocess.TimeoutExpired:
                    continue
            if cancel.is_set():
                raise InterruptedError()
            raise RuntimeError('마이크 녹음을 제시간에 마치지 못했어요.')
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()


class Evaluation:
    """Exclusive local file, only manually selected fictional rehearsal turns."""
    def __init__(self, path, metadata):
        self.path = Path(path)
        if (str(path).startswith(('\\\\', '//')) or self.path.suffix != '.jsonl' or
                not self.path.parent.is_dir() or self.path.exists()):
            raise RuntimeError('기존 파일이 아닌 로컬 JSONL 경로를 지정해 주세요.')
        self.metadata = {key: metadata[key] for key in ('provider', 'model')}
        self.file = None

    def save(self, turn, text):
        if not turn.synthetic or turn.source == 'mic' or turn.cancel.is_set() or IDENTIFIERS.search(turn.text + ' ' + text):
            return False
        if self.file is None:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            self.file = os.fdopen(fd, 'w', encoding='utf-8', newline='\n')
        self.file.write(json.dumps({'schema': 1, 'synthetic': True, 'source': turn.source, **self.metadata,
                                    'input': turn.text, 'answer': text}, ensure_ascii=False) + '\n')
        self.file.flush()
        return True

    def close(self):
        if self.file is not None:
            self.file.close()


def console(state, *, mic, private, line_input=sys.stdin):
    try:
        while not state.stopped and (line := line_input.readline(1025)):
            if len(line) == 1025 and not line.endswith('\n'):
                while line and not line.endswith('\n'):
                    line = line_input.readline(1025)
                continue
            line = line.strip()
            if line in ('/stop', '/exit'):
                return
            if line in ('공개', '/approve'):
                state.choose('approve')
            elif line == '/reject':
                state.choose('reject')
            elif line == '/save-synthetic':
                state.choose('save')
            elif line == '/mic' and mic:
                state.offer('mic')
            elif private and line.startswith('/viewer '):
                state.offer('viewer', line[8:], synthetic=True)
            elif line and not line.startswith('/'):
                state.offer('host', line, synthetic=private)
    finally:
        state.stop()


def watch_chat(state, chat, parse, session_start):
    newest = session_start - 1
    try:
        while not state.stopped and chat.is_alive():
            for item in chat.get().sync_items():
                timestamp = getattr(item, 'timestamp', None)
                question = parse(item.message)
                if question and type(timestamp) is int and timestamp > newest:
                    newest = timestamp
                    state.offer('viewer', question)
            with state.wake:
                state.wake.wait_for(lambda: state.stopped, 1)
    except Exception:
        print('채팅 연결을 읽지 못해 진행자 콘솔을 멈춰요.', flush=True)
    finally:
        state.stop()


def candidate(bridge, turn, *, automatic, voice, notice, history=None, progress=None, no_visible=None, activity=''):
    for retry in range(2 if automatic else 1):
        if turn.cancel.is_set():
            raise InterruptedError()
        source = 'host' if turn.source == 'mic' else turn.source
        prompt = ('운영자가 미리 고른 방송 주제: ' + turn.text +
                  '\n이 주제로 시청자가 자유롭게 상상해 답할 질문 하나만 말하세요. 다른 문장은 쓰지 말고 끝에 ?를 붙이세요.'
                  if source == 'idle' else turn.text)
        if activity:
            prompt = f'마인크래프트에서 방금 선택한 행동: {activity}. 관련 있는 질문에만 참고하세요.\n{prompt}'
        fields = {} if history is None and progress is None else {'history': history, 'progress': progress}
        try:
            text = clean(''.join(bridge.broadcast_candidate(prompt, retry=turn.retry or bool(retry), source=source,
                                                             cancel=turn.cancel, **fields)))
        except RuntimeError as error:
            if no_visible is None or getattr(error, 'code', None) != 'EMPTY_ANSWER':
                raise
            text = ''
        if turn.cancel.is_set():
            raise InterruptedError()
        if not signature(text) and no_visible:
            no_visible()
        try:
            allowed = grounded(text, source) and (not automatic or permits(text, voice=voice) is True)
        except Exception:
            notice('auto_filter_error')
            return ''
        if allowed:
            return text
        if automatic and not retry:
            notice('auto_retry')
    if automatic:
        notice('auto_blocked')
    return ''


def run(bridge, *, chat, parse, obs, voice, motion, automatic, topics, idle_seconds, mic_device, evaluation, metadata, notice):
    state = Schedule(topics, idle_seconds=idle_seconds, output_gap=8 if chat or obs or voice else 0)
    private = not (chat or obs or voice)
    output = Evaluation(evaluation, metadata) if evaluation else None
    ffmpeg = shutil.which('ffmpeg') if mic_device else None
    if mic_device and not ffmpeg:
        raise RuntimeError('마이크 리허설에는 ffmpeg가 필요해요.')
    command = mic_command(ffmpeg, mic_device) if mic_device else None
    print('진행자 콘솔 · 글을 입력하세요' + (' 또는 /mic' if command else '') + ' · /reject 거절 · /stop 종료', flush=True)
    if private:
        print('비공개 리허설 · /viewer 질문으로 가상의 시청자 입력을 시험해요.', flush=True)
    if output:
        print('평가 파일은 /save-synthetic으로, 개인 식별정보 없는 가상 문답임을 확인한 항목만 내보내요.', flush=True)
    Thread(target=console, args=(state,), kwargs={'mic': bool(command), 'private': private}, daemon=True).start()
    if chat:
        Thread(target=watch_chat, args=(state, chat, parse, int(time() * 1000)), daemon=True).start()
    try:
        while not state.stopped:
            if not (turn := state.pick()):
                with state.wake:
                    state.wake.wait(.1)
                continue
            output_text, emitting = '', False
            try:
                if turn.source == 'mic':
                    print('마이크를 5초 동안 듣고 있어요.', flush=True)
                    turn.text = clean(bridge.transcribe(record(command, turn.cancel), turn.cancel))[:300]
                    if not turn.text:
                        print('뚜렷한 말을 인식하지 못했어요.', flush=True)
                        continue
                    if not automatic:
                        print(f'인식한 말: {turn.text}', flush=True)
                answer = candidate(bridge, turn, automatic=automatic, voice=voice, notice=notice)
                if not answer or not signature(answer) or signature(answer) in state.recent_output:
                    if not automatic:
                        print('새로 제안할 문장이 없어요.', flush=True)
                    continue
                if not automatic:
                    needs_review = not private or (output is not None and turn.synthetic)
                    if needs_review and not state.begin_review(turn):
                        continue
                    print(f'[{SOURCES[turn.source]}] 답변 초안: {answer}', flush=True)
                    if needs_review:
                        print('/save-synthetic 또는 /reject' if private else '이 답만 내보내려면 /approve · 거절은 /reject', flush=True)
                        choice = state.await_review(turn)
                        if private and choice == 'save':
                            print('가상 문답을 저장했어요.' if output.save(turn, answer) else '이 항목은 저장하지 않았어요.', flush=True)
                        if choice != 'approve' and not private:
                            continue
                if turn.cancel.is_set():
                    continue
                emitting = True
                output_text = answer  # Count partial output too, to avoid immediate repetitions.
                if voice:
                    def caption(text):
                        if not turn.cancel.is_set() and obs is not None:
                            obs.update_caption(text)

                    bridge.read_aloud(answer, motion=motion() if motion else None,
                                      caption=caption if obs else None, cancel=turn.cancel)
                elif obs is not None and not turn.cancel.is_set():
                    obs.update_obs_text('Answer Text', answer)
                if automatic and not turn.cancel.is_set():
                    notice('auto_sent')
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                if not turn.cancel.is_set():
                    if automatic:
                        notice('auto_output_error' if emitting else 'auto_generation_error')
                    else:
                        print('이번 입력을 마치지 못했어요. 마이크·모델 또는 출력 연결을 확인해 주세요.', flush=True)
            finally:
                state.finish(output_text)
    finally:
        state.stop()
        if output:
            output.close()
