"""Interactive desktop → Node service → local fixture provider, no real chat or output devices."""
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch

from ua_studio_smoke import QApplication, ConfigFile, QFontDatabase, create_panel, wait_for
from newai_broadcast_command import Console
from ua_setup import DEFAULTS
from ua_live_notes import LIVE_NOTES


def main():
    entered, unblock = Event(), Event()
    questions = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, data):
            body = json.dumps(data).encode('utf-8')
            try:
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (ConnectionError, OSError):
                pass

        def do_GET(self):
            self.respond({'data': [{'id': 'fixture'}]})

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            questions.append(req['messages'])
            prompt = req['messages'][-1]['content']
            if '기다리는 답' in prompt:
                entered.set()
                unblock.wait(6)
            content = '' if len(questions) == 1 else '유아의 첫 리허설에 와 주셔서 반갑습니다.'
            self.respond({'choices': [{'message': {'content': content}}]})

    app = QApplication([])
    if font := os.environ.get('NEWAI_SMOKE_FONT'):
        assert QFontDatabase.addApplicationFont(font) >= 0
    with ThreadingHTTPServer(('127.0.0.1', 0), Provider) as provider, TemporaryDirectory() as temp:
        Thread(target=provider.serve_forever, daemon=True).start()
        profile = Path(temp)
        settings = ConfigFile(profile / 'workbench.json', None)
        config = deepcopy(DEFAULTS)
        config.update(obs=True, voice=True, vts=True, providers={'fixture': {'type': 'openai-compatible',
                      'url': f'http://127.0.0.1:{provider.server_port}/v1'}}, ua_model={'provider': 'fixture', 'id': 'fixture'})
        settings.save(config)
        window = create_panel(settings=settings, ticket=profile / 'session')
        window.resize(860, 820)
        window.tabs.setCurrentWidget(window.broadcast_tabs)
        window.show()
        try:
            window.entries['video'].setText('abcdefghijk')
            with patch.object(window, 'checked_python', return_value=sys.executable), patch.object(window, 'secret',
                    side_effect=AssertionError('rehearsal must not read OBS credentials')):
                window.launch_relay(rehearsal=True)
                assert wait_for(app, lambda: window.broadcast_ready), window.broadcast_status.text()
                assert not window.broadcast_has_motion and not window.broadcast_connected
                window.broadcast_input.setText('첫 리허설에서 인사해 주세요.')
                window.broadcast_send.click()
                assert wait_for(app, lambda: window.retry_answer.isEnabled()), window.broadcast_status.text()
                assert window.broadcast_status.text() == LIVE_NOTES['empty'] and not window.broadcast_approve.isEnabled()
                window.retry_answer.click()
                assert wait_for(app, lambda: window.broadcast_approve.isEnabled()), window.broadcast_status.text()
                if screen := os.environ.get('NEWAI_SMOKE_SCREEN'):
                    assert window.grab().save(screen + '-rehearsal.png')
                    window.resize(550, 700)
                    app.processEvents()
                    assert window.grab().save(screen + '-rehearsal-compact.png')
                window.broadcast_approve.click()
                assert wait_for(app, lambda: window.broadcast_status.text() == LIVE_NOTES['rehearsed'])
                assert '유아의 첫 리허설' in window.broadcast_draft.text()

                window.broadcast_input.setText('!ua 가상 시청자 질문입니다.')
                window.viewer_send.click()
                assert wait_for(app, lambda: window.broadcast_reject.isEnabled()), window.broadcast_status.text()
                assert '가상 시청자 답변' in window.broadcast_status.text()
                assert [row['role'] for row in questions[-1]] == ['system', 'user']
                window.broadcast_reject.click()
                assert wait_for(app, lambda: window.broadcast_status.text() == LIVE_NOTES['not_shared'])
                window.broadcast_input.setText('기다리는 답 시험')
                window.broadcast_send.click()
                assert wait_for(app, lambda: entered.is_set() and window.broadcast_status.text() == LIVE_NOTES['generating'])
                assert [row['role'] for row in questions[-1]] == ['system', 'user', 'assistant', 'user']
                window.cancel_answer.click()
                assert wait_for(app, lambda: window.broadcast_status.text() == LIVE_NOTES['cancelled'])
                unblock.set()

                window.broadcast_stop.click()
                assert wait_for(app, lambda: window.broadcast_lane.process is None)
                assert window.service is not None
                window.cli_owner.setChecked(True)
                window.launch_relay(rehearsal=True)
                assert wait_for(app, lambda: window.broadcast_ready and window.broadcast_pair)
                window.cli_copy.click()
                code = QApplication.clipboard().text()
                client = Console(code)
                assert wait_for(app, lambda: not window.broadcast_pair and not QApplication.clipboard().text())
                assert not window.broadcast_send.isEnabled() and not window.broadcast_approve.isEnabled()
                client.request('talk', text='CLI에서 첫 질문입니다.')
                draft = None

                def received():
                    nonlocal draft
                    draft = client.request('poll')['draft']
                    return draft and window.draft_id == draft['id']

                assert wait_for(app, received)
                assert [row['role'] for row in questions[-1]] == ['system', 'user']
                assert not window.broadcast_approve.isEnabled()
                client.request('review', id=draft['id'], approve=True)
                assert wait_for(app, lambda: window.broadcast_status.text() == LIVE_NOTES['rehearsed'])
                client.request('leave')
                assert wait_for(app, lambda: window.broadcast_lane.process is None)
                assert code not in settings.path.read_text(encoding='utf-8')
        finally:
            window.close()
            provider.shutdown()
    print('Real workbench service: no-ID/OBS/voice/VTS rehearsal, empty→retry, viewer rejection, cancel, exclusive console and isolated history passed.')


if __name__ == '__main__':
    main()
