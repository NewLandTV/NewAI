"""One console controller for the already-running broadcast relay, on IPv4 loopback only."""
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import re
from secrets import token_hex
from threading import Lock, Thread
from time import monotonic


class Handler(BaseHTTPRequestHandler):
    timeout = 2

    def log_message(self, *_):
        pass

    def do_POST(self):
        link = self.server.link
        auth = self.headers.get_all('Authorization', [])
        lengths = self.headers.get_all('Content-Length', [])
        if self.path != '/v1/broadcast' or len(auth) != 1 or not link.authorized(auth[0].encode('latin-1')):
            status, data = 403, {}
        elif (self.headers.get('Transfer-Encoding') or len(lengths) != 1 or
              not re.fullmatch(r'[1-9][0-9]{0,3}', lengths[0]) or int(lengths[0]) > 4096 or
              self.headers.get_content_type() != 'application/json'):
            status, data = 400, {}
        else:
            try:
                size = int(lengths[0])
                raw = self.rfile.read(size)
                data = json.loads(raw) if len(raw) == size else None
            except (ValueError, RecursionError, OSError):
                data = None
            status, data = link.request(auth[0].encode('latin-1'), data)
        body = json.dumps(data, ensure_ascii=True).encode('ascii')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Listener(HTTPServer):
    def handle_error(self, *_):
        pass  # Never print request bodies, codes, or exceptions containing them.


class ConsoleLink:
    def __init__(self, session, *, pairing_seconds=120, heartbeat_seconds=18, clock=monotonic):
        self.session, self.clock, self.heartbeat = session, clock, heartbeat_seconds
        self.lock = Lock()
        self.deadline = self.clock() + pairing_seconds
        self.pair, self.lease = token_hex(32), ''
        self.state = {'serial': 0, 'status': '', 'draft': None, 'preview': '', 'retry': False}
        self.server = Listener(('127.0.0.1', 0), Handler)
        self.server.link = self
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': .1}, daemon=True)

    @property
    def code(self):
        return f'{self.server.server_port}.{self.pair}'

    @property
    def paired(self):
        return bool(self.lease)

    def expired(self):
        with self.lock:
            return self.clock() >= self.deadline

    def authorized(self, auth):
        key = self.lease or self.pair
        return bool(key and not self.session.closed.is_set() and not self.expired() and
                    compare_digest(auth, f'Bearer {key}'.encode('ascii')))

    def request(self, auth, data):
        if not self.authorized(auth):
            return 403, {}
        if not isinstance(data, dict) or not isinstance(data.get('op'), str):
            return 400, {}
        op = data['op']
        with self.lock:
            if not self.lease:
                if data != {'op': 'attach'}:
                    return 403, {}
                self.pair, self.lease = '', token_hex(32)
                self.deadline = self.clock() + self.heartbeat
                reply = {'key': self.lease, 'rehearsal': self.session.rehearsal, 'remote': self.remote}
            else:
                self.deadline = self.clock() + self.heartbeat
                reply = dict(self.state)
        if op == 'attach' and 'key' in reply:
            self.session.emit('paired')
        elif op == 'leave':
            self.session.status('console_left')
            self.session.stop()
        elif op in ('talk', 'viewer', 'review', 'cancel', 'retry'):
            # CLI never gets the relay's configure, action, exit-to-shell, or device controls.
            self.session.command(data)
        elif op != 'poll':
            return 400, {}
        return 200, reply

    def publish(self, event, fields):
        with self.lock:
            if event == 'ready':
                self.remote = fields.get('remote') is True
                return
            if event == 'status':
                self.state.update(status=fields['code'], retry=fields.get('retry', False))
                if fields['code'] == 'queued':
                    self.state['preview'] = ''
            elif event == 'draft':
                self.state.update(draft=dict(fields), status='', retry=False, preview='')
            elif event == 'draft_closed':
                self.state['draft'] = None
            elif event == 'preview':
                self.state['preview'] = fields['text']
            else:
                return
            self.state['serial'] += 1

    def __enter__(self):
        self.remote = False
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(1)
        with self.lock:
            self.pair = self.lease = ''
            self.state.clear()
