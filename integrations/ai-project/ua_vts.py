"""Opt-in VTube Studio motion from approved PCM. Tracks only while sound is queued."""
from array import array
from collections import deque
import json
from math import sin, sqrt
from threading import Condition, Thread
from time import monotonic
from uuid import uuid4

from ua_diagnostics import diagnostic


CONTROLS = {'MouthOpen', 'EyeLeftX', 'EyeRightX', 'FaceAngleX', 'FaceAngleY'}


class VTS:
    def __init__(self, port=8001):
        self.port = int(port)
        self.ws = None
        self.token = None
        self.controls = set()

    def __enter__(self):
        import websocket

        self.ws = websocket.create_connection(f'ws://127.0.0.1:{self.port}', timeout=4)
        identity = {'pluginName': 'NewAI U.A. Motion', 'pluginDeveloper': 'NewLandTV'}
        try:
            if self.token is None:
                self.ws.settimeout(45)
                self.token = self.request('AuthenticationToken', identity)['authenticationToken']
                self.ws.settimeout(4)
            accepted = self.request('Authentication', {**identity, 'authenticationToken': self.token})
            if not accepted.get('authenticated'):
                self.token = None
                raise RuntimeError('VTube Studio에서 플러그인 연결을 허용해 주세요.')
            data = self.request('InputParameterList')
            self.controls = CONTROLS & {p['name'] for p in data.get('defaultParameters', [])}
            if not data.get('modelLoaded') or 'MouthOpen' not in self.controls:
                raise RuntimeError('모델을 열고 MouthOpen 입력 매핑을 설정해 주세요.')
            self.ws.settimeout(.5)
        except BaseException:
            self.__exit__()
            raise
        return self

    def request(self, kind, data=None):
        id_ = uuid4().hex
        self.ws.send(json.dumps({'apiName': 'VTubeStudioPublicAPI', 'apiVersion': '1.0',
                                 'requestID': id_, 'messageType': kind + 'Request', 'data': data or {}}))
        reply = json.loads(self.ws.recv())
        if reply.get('requestID') != id_ or reply.get('messageType') != kind + 'Response':
            raise RuntimeError('VTube Studio 요청이 거절됐어요. API와 다른 추적 플러그인을 확인하세요.')
        return reply.get('data', {})

    def feed(self, elapsed, level):
        looking = .23 * sin(elapsed * 1.32)
        values = {'MouthOpen': level, 'EyeLeftX': looking, 'EyeRightX': looking,
                  'FaceAngleX': 4 * sin(elapsed * .93), 'FaceAngleY': 2 * sin(elapsed * 1.65)}
        self.request('InjectParameterData', {'faceFound': True, 'mode': 'set', 'parameterValues': [
            {'id': control, 'value': values[control], 'weight': 1 if control == 'MouthOpen' else .55}
            for control in sorted(self.controls)]})

    def __exit__(self, *_):
        if self.ws is not None:
            self.ws.close(timeout=.25)
            self.ws = None


class Motion:
    step = .05

    def __init__(self, vts):
        self.vts = vts
        self.levels = deque()
        self.condition = Condition()
        self.closed = False
        self.started = None

    def __enter__(self):
        self.thread = Thread(target=self._run, daemon=True)
        self.thread.start()
        return self

    def queue(self, pcm):
        samples = array('h', pcm)
        frame = round(48000 * 2 * self.step)
        levels = []
        for index in range(0, len(samples), frame):
            chunk = samples[index:index + frame:16]
            if chunk:
                rms = sqrt(sum(value * value for value in chunk) / len(chunk))
                levels.append(max(0, min(1, (rms - 180) / 5600)))
        with self.condition:
            self.levels.extend(levels)
            self.condition.notify()

    def _run(self):
        smooth = 0.
        due = 0.
        try:
            while True:
                with self.condition:
                    self.condition.wait_for(lambda: self.levels or self.closed)
                    if self.closed:
                        break
                    now = monotonic()
                    if self.started is None:
                        self.started = now
                    if now < due:
                        self.condition.wait(timeout=due - now)
                        continue
                    while due and now - due > self.step * 2 and len(self.levels) > 1:
                        self.levels.popleft()
                        due += self.step
                    level = self.levels.popleft()
                    if not self.levels:
                        level = 0.  # Release mouth during gaps between chunks.
                    due = max(now, due) + self.step
                smooth = .35 * smooth + .65 * level if level else 0.
                self.vts.feed(now - self.started, smooth)
        except Exception:
            diagnostic('vts_unavailable')

    def __exit__(self, *_):
        with self.condition:
            self.closed = True
            self.levels.clear()
            self.condition.notify_all()
        self.thread.join(timeout=1.2)
        # No more packets: VTS returns control to its original tracker after up to one second.
