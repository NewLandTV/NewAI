"""Ai-project's optional /run newai_broadcast command; never opens an output device."""
from getpass import getpass
from http.client import HTTPConnection, HTTPException
import json
import re
from threading import Event, Lock, Thread

if __package__:
    from .ua_live_notes import LIVE_NOTES
else:
    from ua_live_notes import LIVE_NOTES


class Console:
    def __init__(self, code):
        m = re.fullmatch(r'([1-9][0-9]{0,4})\.([a-f0-9]{64})', code.strip())
        if m is None or not 0 < int(m[1]) < 65536:
            raise RuntimeError('작업대에서 복사한 이번 연결 코드가 필요해요.')
        self.port, self.key = int(m[1]), m[2]
        paired = self.request('attach')
        self.key = paired['key']
        self.rehearsal, self.remote = paired['rehearsal'], paired['remote']

    def request(self, op, **data):
        connection = HTTPConnection('127.0.0.1', self.port, timeout=3)
        try:
            connection.request('POST', '/v1/broadcast', json.dumps({'op': op, **data}),
                               {'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json'})
            with connection.getresponse() as res:
                if res.status != 200:
                    raise RuntimeError('코드가 만료됐거나 연결이 닫혔어요. 작업대에서 CLI 연결을 다시 시작해 주세요.')
                return json.loads(res.read(8192))
        except (OSError, HTTPException, ValueError, KeyError) as error:
            raise RuntimeError('작업대의 진행석에 연결하지 못했어요. 작업대에서 연결 상태를 확인해 주세요.') from error
        finally:
            connection.close()


def run():
    try:
        client = Console(getpass('NewAI 작업대의 CLI 연결 코드: '))
    except (EOFError, KeyboardInterrupt):
        return
    except RuntimeError as error:
        print(error)
        return
    print('비송출 리허설 · 장비 연결 없음' if client.rehearsal else '실제 연결 · 초안은 승인한 뒤 작업대에서만 출력해요.')
    if client.remote:
        print('이 진행석은 운영자가 허용한 외부 모델을 사용해요.')
    print('진행자 질문을 입력하세요. /approve 승인 · /reject 거절 · /cancel 취소 · /retry 다시 보내기 · /exit 종료')
    if client.rehearsal:
        print('/viewer 질문으로 가상 시청자 입력을 시험해요.')

    done, lock = Event(), Lock()
    shown = None

    def monitor():
        nonlocal shown
        serial, status, preview = -1, '', ''
        while not done.is_set():
            try:
                state = client.request('poll')
            except RuntimeError as error:
                if not done.is_set():
                    print(f'\n{error} Enter로 이 명령을 닫아 주세요.', flush=True)
                    done.set()
                return
            if state['serial'] != serial:
                serial = state['serial']
                with lock:
                    if (draft := state['draft']) and draft['id'] != shown:
                        print(f"\n초안: {draft['text']}\n/approve 또는 /reject를 입력하세요.", flush=True)
                    shown = draft['id'] if draft else None
                    if state['preview'] and state['preview'] != preview:
                        print(f"\n리허설 확인: {state['preview']}", flush=True)
                    preview = state['preview']
                    if state['status'] and status != state['status']:
                        print('\n' + LIVE_NOTES.get(state['status'], ''), flush=True)
                    status = state['status']
            done.wait(.25)

    thread = Thread(target=monitor, daemon=True)
    thread.start()
    try:
        while not done.is_set():
            line = input('진행석 > ').strip()[:428]
            if done.is_set() or line == '/exit':
                break
            if line in ('/approve', '/reject'):
                with lock:
                    reference = shown
                if reference:
                    client.request('review', id=reference, approve=line == '/approve')
                else:
                    print('화면에 표시된 초안이 아직 없어요.')
            elif line in ('/cancel', '/retry'):
                client.request(line[1:])
            elif line.startswith('/viewer ') and client.rehearsal:
                client.request('viewer', text=line[8:])
            elif line.startswith('/'):
                print('이 모드에서 사용할 수 없는 명령이에요.')
            elif line:
                client.request('talk', text=line)
    except (EOFError, KeyboardInterrupt):
        pass
    except RuntimeError as error:
        print(error)
    finally:
        done.set()
        try:
            client.request('leave')
        except RuntimeError:
            pass
        thread.join(4)
        client.key = ''


if __name__ == '__main__':
    run()
