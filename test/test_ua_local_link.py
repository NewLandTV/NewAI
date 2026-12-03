from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
import sys
from threading import Event
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integrations/ai-project'))
from ua_local_link import LocalLink, request


class LocalLinkTests(unittest.TestCase):
    def open_link(self, answer, **options):
        link = LocalLink(answer, **options)
        self.addCleanup(link.close)
        self.assertEqual(link.server.server_address, ('127.0.0.1', link.port))
        return link

    def http(self, link, method, path, *, body=None, auth=True, headers=None):
        connection = HTTPConnection('127.0.0.1', link.port, timeout=3)
        try:
            if isinstance(body, dict):
                body = json.dumps(body).encode('utf-8')
            connection.request(method, path, body=body, headers={
                'Content-Type': 'application/json', **({'Authorization': 'Bearer ' + link.token} if auth else {}),
                **(headers or {})})
            with connection.getresponse() as response:
                self.assertIsNone(response.getheader('Access-Control-Allow-Origin'))
                self.assertEqual(response.getheader('Cache-Control'), 'no-store')
                return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_dialogue_context_reset_expiry_and_code_rotation(self):
        history = []
        link = self.open_link(lambda text, turns, _: history.append(turns) or '답: ' + text)
        self.assertEqual(request(link.port, link.token), {'protocol': 1, 'ready': True})
        self.assertTrue(link.contacted.is_set())
        for question in ('하나', '둘', '셋', '넷', '다섯'):
            self.assertEqual(request(link.port, link.token, path='/v1/dialogue', text=question), {'text': '답: ' + question})
        self.assertEqual([row['user'] for row in history[-1]], ['둘', '셋', '넷'])
        self.assertEqual(self.http(link, 'POST', '/v1/reset', body={}), (200, {'reset': True}))
        request(link.port, link.token, path='/v1/dialogue', text='새 맥락')
        self.assertEqual(history[-1], [])
        link.last_turn -= 901
        request(link.port, link.token, path='/v1/dialogue', text='다시 시작')
        self.assertEqual(history[-1], [])
        old_port, old_token = link.port, link.token
        link.close()
        self.assertFalse(link.history)
        with self.assertRaises(RuntimeError):
            request(old_port, old_token)
        again = self.open_link(lambda *_: '다시')
        self.assertNotEqual(old_token, again.token)
        with self.assertRaisesRegex(RuntimeError, '코드를'):
            request(again.port, old_token)

    def test_bad_inputs_and_secrets_never_reach_model(self):
        def must_not_answer(*_):
            self.fail('validation must not call the model')

        link = self.open_link(must_not_answer)
        for method, path, kwargs, code in (
            ('GET', '/v1/status', {'auth': False}, 401),
            ('POST', '/v1/action', {'body': {'text': '!spin'}}, 404),
            ('POST', '/v1/reset', {'body': {'source': 'live'}}, 400),
            ('POST', '/v1/dialogue', {'body': b'{'}, 400),
            ('POST', '/v1/dialogue', {'body': {'text': '짧은 말', 'history': []}}, 400),
            ('POST', '/v1/dialogue', {'body': {'text': '가' * 421}}, 400),
            ('POST', '/v1/dialogue', {'body': {'text': '가\n나'}}, 400),
            ('POST', '/v1/dialogue', {'body': b'A' * 4097}, 413),
            ('POST', '/v1/dialogue', {'body': b'{}', 'headers': {'Content-Type': 'text/plain'}}, 415),
        ):
            with self.subTest(path=path, code=code):
                status, value = self.http(link, method, path, **kwargs)
                self.assertEqual(status, code)
                self.assertNotIn(link.token, json.dumps(value))

    def test_turn_cancels_on_deadline_client_disconnect_and_session_stop(self):
        for mode in ('deadline', 'client', 'closed'):
            with self.subTest(mode=mode):
                started, cancelled = Event(), Event()

                def answer(_text, _turns, cancel):
                    started.set()
                    end = time.monotonic() + 4
                    while not cancel.is_set() and time.monotonic() < end:
                        time.sleep(.01)
                    if cancel.is_set():
                        cancelled.set()
                        raise InterruptedError()
                    return '늦은 답변'

                link = self.open_link(answer, turn_seconds=1 if mode == 'deadline' else 10)
                body = b'{"text":"synthetic"}'
                with ThreadPoolExecutor(max_workers=1) as executor:
                    if mode == 'client':
                        with socket.create_connection(('127.0.0.1', link.port), timeout=3) as client:
                            client.sendall((f'POST /v1/dialogue HTTP/1.1\r\nHost: 127.0.0.1\r\n'
                                            f'Authorization: Bearer {link.token}\r\nContent-Type: application/json\r\n'
                                            f'Content-Length: {len(body)}\r\n\r\n').encode('ascii') + body)
                            self.assertTrue(started.wait(2))
                        self.assertTrue(cancelled.wait(2))
                    else:
                        future = executor.submit(request, link.port, link.token, path='/v1/dialogue', text='합성 시험')
                        self.assertTrue(started.wait(2))
                        self.assertEqual(self.http(link, 'POST', '/v1/reset', body={}), (409, {'error': 'busy'}))
                        if mode == 'closed':
                            link.close()
                        with self.assertRaisesRegex(RuntimeError, '응답이 늦어' if mode == 'deadline' else '연결'):
                            future.result(timeout=3)
                        self.assertTrue(cancelled.wait(1))
                self.assertFalse(link.history)
