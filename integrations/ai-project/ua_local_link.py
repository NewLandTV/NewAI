"""Session-scoped loopback dialogue for separately built Ai-project clients."""
from collections import deque
import hmac
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from secrets import token_hex
from select import select
from threading import BoundedSemaphore, Event, Lock, Thread
from time import monotonic

from workbench_client import WorkbenchError


ADDRESS = '127.0.0.1'
CONTRACT = 1
MAX_BODY = 4096
TURN_SECONDS = 90


class TurnCancel:
    def __init__(self, closed, connection, seconds):
        self.closed, self.connection = closed, connection
        self.expires = monotonic() + seconds

    def reason(self):
        if self.closed.is_set():
            return 'closed'
        try:
            if select([self.connection], [], [], 0)[0]:
                return 'client'  # EOF or extra data; this connection handles exactly one request.
        except (OSError, ValueError):
            return 'client'
        return 'timeout' if monotonic() >= self.expires else None

    def is_set(self):
        return self.reason() is not None


class Listener(ThreadingHTTPServer):
    request_queue_size = 8

    def __init__(self, session):
        self.session = session
        self.slots = BoundedSemaphore(6)
        super().__init__((ADDRESS, 0), Handler)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, *_):
        pass  # Don't log chat content, headers, or a client disconnect.

    def service_actions(self):
        session = self.session
        if session.history and monotonic() - session.last_turn > 900 and session.turn.acquire(blocking=False):
            try:
                if monotonic() - session.last_turn > 900:
                    session.history.clear()
            finally:
                session.turn.release()


class Handler(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *_):
        pass

    def reply(self, status, **value):
        body = json.dumps(value, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        session = self.server.session
        headers = self.headers.get_all('Authorization', [])
        if (session.closed.is_set() or len(headers) != 1 or not session.authorization or not
                hmac.compare_digest(headers[0].encode('latin-1'), session.authorization)):
            self.reply(401, error='pairing_required')
            return False
        return True

    def do_GET(self):
        if not self.allowed():
            return
        if self.path != '/v1/status':
            self.reply(404, error='not_found')
            return
        self.server.session.contacted.set()
        self.reply(200, protocol=CONTRACT, ready=True)

    def do_POST(self):
        if not self.allowed():
            return
        if self.path not in ('/v1/dialogue', '/v1/reset'):
            self.reply(404, error='not_found')
            return
        lengths = self.headers.get_all('Content-Length', [])
        if (self.headers.get('Transfer-Encoding') is not None or len(lengths) != 1 or
                not re.fullmatch(r'[0-9]{1,4}', lengths[0]) or not 1 <= int(lengths[0]) <= MAX_BODY):
            self.reply(413, error='invalid_length')
            return
        if self.headers.get_content_type() != 'application/json':
            self.reply(415, error='use_json')
            return
        try:
            size = int(lengths[0])
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError('incomplete body')
            data = json.loads(body.decode('utf-8'))
        except (UnicodeDecodeError, ValueError, OSError, RecursionError):
            self.reply(400, error='invalid_body')
            return
        session = self.server.session
        if self.path == '/v1/reset':
            if data != {}:
                self.reply(400, error='invalid_body')
            elif not session.turn.acquire(blocking=False):
                self.reply(409, error='busy')
            else:
                try:
                    session.history.clear()
                    self.reply(200, reset=True)
                finally:
                    session.turn.release()
            return
        if (not isinstance(data, dict) or set(data) != {'text'} or not isinstance(data['text'], str) or
                not 1 <= len(data['text'].strip()) <= 420 or any(ord(char) < 32 or 0xd800 <= ord(char) <= 0xdfff for char in data['text'])):
            self.reply(400, error='invalid_text')
            return
        session.contacted.set()
        if not session.turn.acquire(blocking=False):
            self.reply(409, error='busy')
            return
        cancel = TurnCancel(session.closed, self.connection, session.turn_seconds)
        try:
            text = data['text'].strip()
            if monotonic() - session.last_turn > 900:
                session.history.clear()
            if cancel.is_set():
                raise InterruptedError()
            answer = session.answer(text, list(session.history), cancel)
            if cancel.is_set():
                raise InterruptedError()
            if not isinstance(answer, str) or not answer.strip():
                self.reply(502, error='no_answer')
                return
            answer = answer.strip()[:500]
            session.history.append({'user': text, 'assistant': answer})
            session.last_turn = monotonic()
            self.reply(200, text=answer)
        except WorkbenchError as error:
            status, name = {'BUSY': (409, 'busy'), 'TIMEOUT': (504, 'timeout')}.get(error.code, (503, 'model_unavailable'))
            self.reply(status, error=name)
        except InterruptedError:
            if cancel.reason() == 'timeout':
                self.reply(504, error='timeout')
        except RuntimeError:
            self.reply(503, error='model_unavailable')
        finally:
            if session.closed.is_set():
                session.history.clear()
            session.turn.release()


class LocalLink:
    def __init__(self, answer, *, turn_seconds=TURN_SECONDS):
        self.answer = answer
        self.turn_seconds = turn_seconds
        self.closed = Event()
        self.contacted = Event()
        self.turn = Lock()
        self.history = deque(maxlen=3)
        self.last_turn = 0.
        self.token = token_hex(32)
        self.authorization = f'Bearer {self.token}'.encode('ascii')
        self.server = Listener(self)
        self.port = self.server.server_port
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': .08}, daemon=True)
        self.thread.start()

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        self.server.shutdown()
        self.server.server_close()
        self.token = ''
        self.authorization = b''
        if self.turn.acquire(blocking=False):
            try:
                self.history.clear()
            finally:
                self.turn.release()


def request(port, token, *, path='/v1/status', text=None):
    """Reference client, intentionally fixed to loopback with no web-proxy fallback."""
    connection = HTTPConnection(ADDRESS, port, timeout=100 if text is not None else 3)
    try:
        headers = {'Authorization': f'Bearer {token}'}
        if text is None:
            connection.request('GET', path, headers=headers)
        else:
            connection.request('POST', path, json.dumps({'text': text}), {**headers, 'Content-Type': 'application/json'})
        with connection.getresponse() as response:
            value = json.loads(response.read(8192))
            if response.status != 200:
                message = {'busy': '모델이 처리 중이에요. 잠시 뒤 다시 질문해 주세요.',
                           'timeout': '응답이 늦어 이번 질문을 중지했어요. 잠시 뒤 다시 시도해 주세요.',
                           'pairing_required': '연결 코드를 다시 확인해 주세요.'}.get(value.get('error'),
                           '답을 받지 못했어요. 에이전트와 실행 준비를 확인해 주세요.')
                raise RuntimeError(message)
            return value
    except (OSError, ValueError, HTTPException):
        raise RuntimeError('연결을 확인하지 못했어요. 연결을 다시 열고 주소와 코드를 확인해 주세요.') from None
    finally:
        connection.close()
