"""Local OBS WebSocket v5 adapter: check one text source or update it after approval."""
import base64
import hashlib
import json
from time import monotonic
from uuid import uuid4


class LocalOBS:
    def __init__(self, port, password, source):
        self.port, self.password, self.source = int(port), password, source
        self.ws = None

    def _recv(self):
        return json.loads(self.ws.recv())

    def _send(self, opcode, data):
        self.ws.send(json.dumps({'op': opcode, 'd': data}, ensure_ascii=False))

    def __enter__(self):
        import websocket

        try:
            self.ws = websocket.create_connection(f'ws://127.0.0.1:{self.port}', timeout=4)
            hello = self._recv()
            if hello.get('op') != 0:
                raise RuntimeError('unexpected hello')
            data = {'rpcVersion': 1, 'eventSubscriptions': 0}
            if auth := hello['d'].get('authentication'):
                def b64_digest(value):
                    return base64.b64encode(hashlib.sha256(value.encode()).digest()).decode()

                data['authentication'] = b64_digest(b64_digest(self.password + auth['salt']) + auth['challenge'])
            self._send(1, data)
            if self._recv().get('op') != 2:
                raise RuntimeError('identification rejected')
        except Exception:
            self.__exit__()
            raise RuntimeError('OBS에 연결하지 못했어요. WebSocket 포트와 비밀번호를 확인하세요.') from None
        return self

    def request(self, kind, payload, *, timeout=4):
        id_ = uuid4().hex
        try:
            deadline = monotonic() + timeout
            self.ws.settimeout(timeout)
            self._send(6, {'requestType': kind, 'requestId': id_, 'requestData': payload})
            while (remaining := deadline - monotonic()) > 0:
                self.ws.settimeout(remaining)
                result = self._recv()
                if result.get('op') != 7 or result['d'].get('requestId') != id_:
                    continue  # A response to a timed-out caption may still arrive.
                data = result['d']
                if not data['requestStatus']['result']:
                    break
                return data.get('responseData', {})
            raise RuntimeError('request rejected or expired')
        except Exception:
            raise RuntimeError('OBS 자막 소스에 접근하지 못했어요. 소스 이름과 연결을 확인하세요.') from None

    def check_source(self):
        data = self.request('GetInputSettings', {'inputName': self.source})
        if not str(data.get('inputKind', '')).startswith(('text_gdiplus', 'text_ft2_source')):
            raise RuntimeError('OBS에서 텍스트 소스를 선택해 주세요.')

    def update_obs_text(self, _default_name, answer):
        self.request('SetInputSettings', {'inputName': self.source, 'inputSettings': {'text': answer}, 'overlay': True})

    def update_caption(self, text):
        self.request('SetInputSettings', {'inputName': self.source, 'inputSettings': {'text': text}, 'overlay': True}, timeout=.4)

    def __exit__(self, *_):
        if self.ws is not None:
            try:
                self.ws.close(timeout=.25)
            finally:
                self.ws = None
