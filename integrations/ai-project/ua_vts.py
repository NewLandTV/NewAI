"""Optional VTube Studio connection, signal checks and playback-timed motion."""
from array import array
from collections import deque
from contextlib import contextmanager
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
import json
from math import pi, sin, sqrt
import os
from pathlib import Path
from sys import byteorder
from threading import Event, Lock, Thread
from time import monotonic, sleep
from uuid import uuid4

from ua_diagnostics import diagnostic


IDENTITY = {'pluginName': 'NewAI U.A. Motion', 'pluginDeveloper': 'NewLandTV'}
API = {'apiName': 'VTubeStudioPublicAPI', 'apiVersion': '1.0'}
GROUPS = {
    'mouth': ('MouthOpen',),
    'gaze': ('EyeLeftX', 'EyeRightX', 'EyeLeftY', 'EyeRightY'),
    'head': ('FaceAngleX', 'FaceAngleY', 'FaceAngleZ'),
}
LIVE2D = {'mouth': {'ParamMouthOpenY'}, 'gaze': {'ParamEyeBallX', 'ParamEyeBallY'},
          'head': {'ParamAngleX', 'ParamAngleY', 'ParamAngleZ'}}
CONTROLS = set().union(*GROUPS.values())
STRENGTHS = {'off': 0, 'soft': .55, 'normal': 1.}
MESSAGES = {
    'vts_permission_wait': 'VTube Studio에서 NewAI 플러그인 허용을 선택해 주세요.',
    'vts_connected': 'VTube Studio 연결·권한을 확인했어요. 실제 모델 움직임은 별도로 확인하세요.',
    'vts_motion': 'VTube Studio가 움직임 신호를 받았어요. 화면의 캐릭터 움직임은 직접 확인하세요.',
    'vts_inputs_restored': 'VTube Studio의 움직임 입력을 다시 찾았어요.',
    'vts_mouth_restored': '입 움직임 신호를 다시 받았어요.',
    'vts_no_dependency': 'VTube Studio 연결 도구가 없어요. 작업대의 모델 준비를 다시 실행해 주세요.',
    'vts_port': 'VTube Studio 포트가 올바르지 않아요. 연결 설정의 숫자를 확인해 주세요.',
    'vts_offline': 'VTube Studio에 연결하지 못했어요. 프로그램, 플러그인 API 켜기, 포트를 확인해 주세요.',
    'vts_api_off': 'VTube Studio 설정에서 플러그인 API를 켜 주세요.',
    'vts_auth': 'NewAI 플러그인 권한이 거부되었거나 만료됐어요. VTube Studio 설정을 확인하고 다시 연결하세요.',
    'vts_auth_pending': '플러그인 허용 창이 이미 열려 있어요. VTube Studio에서 처리하고 다시 연결하세요.',
    'vts_auth_timeout': '플러그인 허용 응답을 받지 못했어요. VTube Studio 설정을 확인하고 다시 연결하세요.',
    'vts_no_model': 'VTube Studio에 열린 Live2D 모델이 없어요. 모델을 열면 다시 연결해요.',
    'vts_missing_input': '일부 움직임에 필요한 VTube Studio 입력이 없어요. 작업대에서 입·시선·고개를 각각 확인하세요.',
    'vts_conflict': '다른 플러그인이 같은 입력을 제어하고 있어요. 해당 플러그인을 끄거나 입력을 바꿔 주세요.',
    'vts_timeout': 'VTube Studio 응답이 늦어요. 잠시 뒤 다시 연결해요.',
    'vts_disconnected': 'VTube Studio 연결이 끊겼어요. 자막·음성과 별도로 다시 연결을 시도해요.',
    'vts_protocol': 'VTube Studio 응답 형식이 맞지 않아요. 포트와 프로그램 버전을 확인해 주세요.',
    'vts_rejected': 'VTube Studio가 움직임 요청을 거절했어요. 작업대에서 각 입력을 시험해 주세요.',
    'vts_internal': '움직임을 중지했어요. 자막·음성은 계속 사용할 수 있어요.',
}
ERROR_CODES = {1: 'vts_api_off', 8: 'vts_auth', 9: 'vts_auth', 50: 'vts_auth', 51: 'vts_auth_pending',
               453: 'vts_missing_input', 454: 'vts_conflict'}
PERMANENT = {'vts_no_dependency', 'vts_port', 'vts_auth', 'vts_auth_pending', 'vts_auth_timeout'}


class VTSIssue(RuntimeError):
    def __init__(self, code, error_id=None):
        super().__init__(MESSAGES[code])
        self.code, self.error_id = code, error_id


class VTS:
    def __init__(self, port=8001, *, stopped=lambda: False, notice=lambda *_: None):
        self.port = port
        self.stopped = stopped
        self.notice = notice
        self.ws = self.token = None
        self.controls = set()

    def __enter__(self):
        try:
            import websocket
        except ImportError:
            raise VTSIssue('vts_no_dependency') from None
        self.wire = websocket
        try:
            port = int(self.port)
            if not 1 <= port <= 65535:
                raise ValueError
        except (TypeError, ValueError):
            raise VTSIssue('vts_port') from None
        try:
            self.ws = websocket.create_connection(f'ws://127.0.0.1:{port}', timeout=1)
        except websocket.WebSocketBadStatusException:
            raise VTSIssue('vts_protocol') from None
        except (OSError, websocket.WebSocketException):
            raise VTSIssue('vts_offline') from None
        try:
            state = self.request('APIState')
            if state.get('active') is False:
                raise VTSIssue('vts_api_off')
            if state.get('active') is not True:
                raise VTSIssue('vts_protocol')
            if not self.token:
                self.notice('vts_permission_wait', None)
                self.token = self.request('AuthenticationToken', IDENTITY, timeout=45).get('authenticationToken')
                if not isinstance(self.token, str) or not self.token or not self.token.isascii() or len(self.token) > 64:
                    raise VTSIssue('vts_protocol')
            accepted = self.request('Authentication', {**IDENTITY, 'authenticationToken': self.token})
            if accepted.get('authenticated') is not True:
                raise VTSIssue('vts_auth')
            self.refresh()
        except BaseException:
            self.__exit__()
            raise
        return self

    def request(self, kind, data=None, *, timeout=.7):
        if self.stopped():
            raise VTSIssue('vts_disconnected')
        id_ = uuid4().hex
        deadline = monotonic() + timeout
        try:
            self.ws.settimeout(.25)
            self.ws.send(json.dumps({**API, 'requestID': id_, 'messageType': kind + 'Request', 'data': data or {}}))
            while not self.stopped() and (remaining := deadline - monotonic()) > 0:
                self.ws.settimeout(min(.25, remaining))
                try:
                    frame = self.ws.recv()
                except (TimeoutError, self.wire.WebSocketTimeoutException):
                    continue
                if not frame:
                    raise VTSIssue('vts_disconnected')
                reply = json.loads(frame)
                if not isinstance(reply, dict) or reply.get('apiName') != API['apiName'] or reply.get('apiVersion') != '1.0':
                    raise VTSIssue('vts_protocol')
                if reply.get('requestID') != id_:
                    continue  # Ignore events and late replies; never use them as acknowledgements.
                response = reply.get('data')
                if not isinstance(response, dict):
                    raise VTSIssue('vts_protocol')
                if reply.get('messageType') == 'APIError':
                    error_id = response.get('errorID')
                    if type(error_id) is not int:
                        raise VTSIssue('vts_protocol')
                    raise VTSIssue(ERROR_CODES.get(error_id, 'vts_rejected'), error_id)
                if reply.get('messageType') != kind + 'Response':
                    raise VTSIssue('vts_protocol')
                return response
        except (OSError, self.wire.WebSocketException):
            raise VTSIssue('vts_disconnected') from None
        except ValueError:
            raise VTSIssue('vts_protocol') from None
        raise VTSIssue('vts_auth_timeout' if kind == 'AuthenticationToken' else 'vts_timeout')

    @staticmethod
    def parameters(response, key):
        rows = response.get(key)
        if not isinstance(rows, list):
            raise VTSIssue('vts_protocol')
        return {row['name'] for row in rows if isinstance(row, dict) and isinstance(row.get('name'), str)}

    def refresh(self):
        response = self.request('InputParameterList')
        if response.get('modelLoaded') is False:
            raise VTSIssue('vts_no_model')
        if response.get('modelLoaded') is not True:
            raise VTSIssue('vts_protocol')
        self.controls = self.parameters(response, 'defaultParameters') & CONTROLS
        if not self.controls:
            raise VTSIssue('vts_missing_input')

    def check_mapping(self):
        model = self.request('Live2DParameterList')
        if model.get('modelLoaded') is False:
            raise VTSIssue('vts_no_model')
        known = self.parameters(model, 'parameters')
        labels = {'mouth': '입', 'gaze': '시선', 'head': '고개'}
        summary = ' · '.join(f'{labels[group]} 입력 {len(self.controls.intersection(inputs))}/{len(inputs)}개'
                             for group, inputs in GROUPS.items())
        standard = ', '.join(sorted(known & set().union(*LIVE2D.values()))) or '없음(사용자 지정 가능)'
        return f'연결·권한 확인: {summary}. 모델의 표준 출력 후보: {standard}. 실제 매핑은 움직임 시험으로 확인하세요.'

    def inject(self, values, *, mode):
        parameters = [{'id': name, 'value': value} for name, value in values.items() if name in self.controls]
        if not parameters:
            return False
        self.request('InjectParameterData', {'mode': mode, 'parameterValues': parameters})
        return True

    def action_catalog(self):
        from ua_actions import HOTKEY, HOTKEY_TYPES, MODEL_ID

        data = self.request('HotkeysInCurrentModel')
        if data.get('modelLoaded') is False:
            raise VTSIssue('vts_no_model')
        model = data.get('modelID')
        rows = data.get('availableHotkeys')
        if data.get('modelLoaded') is not True or not isinstance(model, str) or not MODEL_ID.fullmatch(model) or not isinstance(rows, list):
            raise VTSIssue('vts_protocol')
        keys = {}
        for row in rows[:200]:
            if not isinstance(row, dict):
                continue
            id_, name, kind = (row.get(k) for k in ('hotkeyID', 'name', 'type'))
            if (isinstance(kind, str) and kind in HOTKEY_TYPES and isinstance(id_, str) and HOTKEY.fullmatch(id_) and
                    isinstance(name, str)):
                keys[id_] = ' '.join(name.split())[:80] or '이름 없는 단축 동작'
        return model, keys

    def trigger(self, id_):
        if self.request('HotkeyTrigger', {'hotkeyID': id_}).get('hotkeyID') != id_:
            raise VTSIssue('vts_protocol')

    def test_motion(self, group):
        if not self.controls.intersection(GROUPS[group]):
            raise VTSIssue('vts_missing_input')
        # Deliberately hold poses long enough for the operator to see them, without touching other groups.
        started = monotonic()
        while (elapsed := monotonic() - started) < 2.4:
            phase = sin(pi * elapsed / 1.2)
            values = {'mouth': {'MouthOpen': .8 * abs(phase)},
                      'gaze': {**dict.fromkeys(GROUPS['gaze'][:2], .55 * phase),
                               **dict.fromkeys(GROUPS['gaze'][2:], .25 * phase)},
                      'head': {'FaceAngleX': 10 * phase, 'FaceAngleY': 5 * phase, 'FaceAngleZ': 6 * phase}}[group]
            if not self.inject(values, mode='set' if group == 'mouth' else 'add'):
                raise VTSIssue('vts_missing_input')
            sleep(.08)
        if group == 'mouth':
            self.inject({'MouthOpen': 0.}, mode='set')

    def __exit__(self, *_):
        if self.ws is not None:
            try:
                self.ws.close(timeout=.15)
            except Exception:
                pass  # A dead socket cannot retain ownership; VTS expires injection automatically.
            finally:
                self.ws = None


# Each phrase has a distinct silhouette. The envelope starts and ends at rest to avoid snapping.
POSES = ((.24, .03, 4., 0., 1.8), (0., -.15, .5, -4., 0.), (-.28, .02, -4.8, 1., -2.),
         (.035, .13, 1., 4., 3.), (-.11, .025, -1., 0., -3.))


def pose(elapsed, strength, speaking):
    slot, offset = divmod(elapsed, 4.8)
    x, y, yaw, pitch, roll = POSES[int(slot) % len(POSES)]
    amount = strength * (.24 if speaking else 1) * sin(pi * offset / 4.8) ** 2
    return {'EyeLeftX': x * amount, 'EyeRightX': x * amount, 'EyeLeftY': y * amount, 'EyeRightY': y * amount,
            'FaceAngleX': yaw * amount, 'FaceAngleY': pitch * amount, 'FaceAngleZ': roll * amount}


def python_pcm_levels(pcm, step):
    samples = array('h', pcm[:len(pcm) - len(pcm) % 4])
    if byteorder != 'little':
        samples.byteswap()
    frame = round(48000 * step) * 2  # ffplay expects 48 kHz, stereo, signed 16-bit PCM.
    for index in range(0, len(samples), frame):
        chunk = samples[index:index + frame]
        rms = sqrt(sum(value * value for value in chunk) / len(chunk))
        yield max(0., min(1., (rms - 150) / 5100))


@lru_cache(maxsize=1)
def native_audio():
    path = Path(__file__).resolve().parents[2] / 'model/pcm_core.py'
    if path.is_file():
        spec = spec_from_file_location('newai_pcm_core', path)
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    return None  # Legacy Ai-project copies still work without native code.


def pcm_levels(pcm, step):
    if os.getenv('NEWAI_NATIVE') == '1' and (module := native_audio()):
        if (levels := module.levels(pcm, round(48000 * step) * 2)) is not None:
            yield from levels
            return
    yield from python_pcm_levels(pcm, step)


class PlaybackEnvelope:
    def __init__(self, step):
        self.step = step
        self.levels = deque()
        self.due = None
        self.current = None
        self.updated = 0.
        self.lock = Lock()

    def queue(self, pcm):
        levels = list(pcm_levels(pcm, self.step))
        with self.lock:
            if not self.levels and (self.due is None or self.due < monotonic()):
                self.due = monotonic()
            self.levels.extend(levels)

    def follow(self, level):
        with self.lock:
            self.current = level
            self.updated = monotonic()

    def sample(self, now):
        with self.lock:
            if self.current is not None and now - self.updated < .16:
                return self.current
            level = None
            while self.levels and self.due <= now:
                level = self.levels.popleft()
                self.due += self.step
            if level is not None and now - self.due >= self.step:
                return None  # A stalled/reconnecting transport must not replay stale speech.
            return level

    def clear(self):
        with self.lock:
            self.levels.clear()
            self.due = None
            self.current = None
            self.updated = 0.


def console_status(code, _error_id=None):
    print(f'[움직임] {MESSAGES[code]}', flush=True)


class ActionReactor:
    """Runs on the same VTS socket owner as lips/idle, never on the chat or GUI thread."""
    def __init__(self, queue, *, catalog=lambda *_: None, clock=monotonic):
        self.queue, self.show_catalog, self.clock = queue, catalog, clock
        self.refresh = Event()
        self.model = self.action = None
        self.started = self.due = self.next_catalog = 0.
        self.snapshot = None

    def connected(self, ready):
        self.model = self.action = None
        self.snapshot = None
        self.queue.connection(False)
        if ready:
            self.refresh.set()
        else:
            self.show_catalog('', {}, False)

    def catalog(self, vts):
        model, keys = vts.action_catalog()
        changed = self.model is not None and model != self.model
        if changed:
            self.action = None  # Do not send even a neutral frame to the wrong model.
            vts.refresh()
        self.model = model
        self.next_catalog = self.clock() + (.4 if self.action else 2.)
        self.queue.connection(True, changed=changed)
        snapshot = model, keys, 'FaceAngleX' in vts.controls
        if snapshot != self.snapshot:
            self.snapshot = snapshot
            self.show_catalog(*snapshot)
        return model, keys

    def tick(self, vts):
        requested = self.refresh.is_set()
        if requested or self.clock() >= self.next_catalog:
            if requested:
                self.refresh.clear()
            self.catalog(vts)
        now = self.clock()
        if self.action is not None:
            if not self.queue.current(self.action) or now - self.started >= 1.55:
                code = self.send_head(vts, 0.)
                self.queue.finish(self.action, code or 'sent')
                self.action = None
                return True
            if now >= self.due:
                elapsed = now - self.started
                value = 13 * sin(2 * pi * elapsed / .76) * sin(pi * elapsed / 1.55)
                if code := self.send_head(vts, value):
                    self.queue.finish(self.action, code)
                    self.action = None
                self.due = now + .08
            return True
        if not (row := self.queue.take()):
            return False
        try:
            model, keys = self.catalog(vts)
            if not self.queue.current(row):
                return False
            if row.kind == 'shake':
                if 'FaceAngleX' not in vts.controls:
                    self.queue.finish(row, 'unmapped')
                    return False
                self.action, self.started, self.due = row, self.clock(), 0.
                self.next_catalog = self.started + .4
                return True
            binding = self.queue.binding(row.kind)
            if not binding or binding['model'] != model or binding['key'] not in keys:
                self.queue.finish(row, 'unmapped')
            elif self.queue.current(row):
                vts.trigger(binding['key'])
                self.queue.finish(row, 'sent')
        except VTSIssue as error:
            if error.code not in ('vts_rejected', 'vts_conflict', 'vts_missing_input'):
                raise
            self.queue.finish(row, 'rejected')
        return False

    @staticmethod
    def send_head(vts, value):
        try:
            return None if vts.inject({'FaceAngleX': value}, mode='add') else 'unmapped'
        except VTSIssue as error:
            if error.code not in ('vts_rejected', 'vts_conflict', 'vts_missing_input'):
                raise
            return 'rejected'


class Motion:
    """One socket owner for the session. Failures never propagate to OBS or the player."""
    step = .05

    def __init__(self, port=8001, *, strength=1., notice=console_status, reactor=None):
        self.closed = Event()
        self.notice = notice
        self.vts = VTS(port, stopped=self.closed.is_set, notice=self.report)
        self.track = PlaybackEnvelope(self.step)
        self.strength = strength
        self.states = {}
        self.reactor = reactor

    def report(self, code, error_id=None, *, channel='connection'):
        state = (code, error_id)
        if not self.closed.is_set() and self.states.get(channel) != state:
            self.states[channel] = state
            diagnostic(code, error_id=error_id)
            self.notice(code, error_id)

    def __enter__(self):
        self.thread = Thread(target=self._run, daemon=True, name='newai-vts')
        self.thread.start()
        return self

    @contextmanager
    def speech(self):
        self.track.clear()
        try:
            yield self.track
        finally:
            self.track.clear()

    def _stream(self, started):
        self.report('vts_connected')
        next_mapping = monotonic() + 4
        next_idle = mouth_retry = 0.
        mouth_open = motion_sent = False
        smooth = 0.
        while not self.closed.is_set():
            now = monotonic()
            if now >= next_mapping:
                self.vts.refresh()
                next_mapping = now + 4
            if 'MouthOpen' not in self.vts.controls or (self.strength and any(
                    not self.vts.controls.intersection(GROUPS[group]) for group in ('gaze', 'head'))):
                self.report('vts_missing_input', channel='inputs')
            elif self.states.get('inputs', (None,))[0] == 'vts_missing_input':
                self.report('vts_inputs_restored', channel='inputs')
            level = self.track.sample(now)
            speaking = level is not None
            sent = False
            acting = self.reactor.tick(self.vts) if self.reactor else False
            if self.strength and now >= next_idle:
                values = pose(now - started, self.strength, speaking)
                if acting:
                    values.pop('FaceAngleX')
                sent = self.vts.inject(values, mode='add')
                next_idle = now + .10
            if (speaking or mouth_open) and now >= mouth_retry:
                smooth = (.60 * level + .40 * smooth) if speaking and level else 0.
                try:
                    sent = self.vts.inject({'MouthOpen': smooth}, mode='set') or sent
                    if 'MouthOpen' in self.vts.controls and self.states.get('mouth', (None,))[0] == 'vts_conflict':
                        self.report('vts_mouth_restored', channel='mouth')
                    mouth_open = speaking
                except VTSIssue as error:
                    if error.code != 'vts_conflict':
                        raise
                    self.report(error.code, error.error_id, channel='mouth')
                    mouth_open = False
                    mouth_retry = now + 4
            if sent and not motion_sent:
                self.report('vts_motion')
                motion_sent = True
            self.closed.wait(max(0., self.step - (monotonic() - now)))

    def _run(self):
        started = monotonic()
        delay = 1.
        while not self.closed.is_set():
            try:
                with self.vts:
                    delay = 1.
                    self.states.pop('inputs', None)
                    self.states.pop('mouth', None)
                    if self.reactor:
                        self.reactor.connected(True)
                    try:
                        self._stream(started)
                    finally:
                        if self.reactor:
                            self.reactor.connected(False)
            except VTSIssue as error:
                self.report(error.code, error.error_id)
                if error.code in PERMANENT:
                    break
            except Exception:
                self.report('vts_internal')
                break
            if self.closed.wait(delay):
                break
            delay = min(delay * 2, 10.)

    def __exit__(self, *_):
        self.closed.set()
        self.track.clear()
        self.thread.join(timeout=1.4)
        # No keepalives after stop: VTS hands inputs back to the prior tracker within a second.
