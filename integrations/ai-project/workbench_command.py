"""Optional Ai-project provider; without the workbench no inference is started."""
from collections import deque
import json
from pathlib import Path
from threading import Lock
from time import monotonic

from .workbench_client import Workbench


class Provider:
    def __init__(self, client):
        self.client = client
        self.history = deque(maxlen=3)
        self.last_turn = 0
        self.lock = Lock()

    def get_response(self, message):
        message = message.strip()[:420]
        if not message:
            return
        with self.lock:
            if monotonic() - self.last_turn >= 900:
                self.history.clear()
            answer = self.client.request('answer', prompt=message, history=list(self.history))
            if answer:
                self.history.append({'user': message, 'assistant': answer[:500]})
                self.last_turn = monotonic()
        if answer:
            yield answer[:350]

    def reset(self):
        with self.lock:
            self.history.clear()

    def close(self):
        self.reset()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def create_provider():
    link = json.loads(Path(__file__).with_name('newai_link.json').read_text(encoding='utf-8'))
    return Provider(Workbench(link['ticket'], 'ai-project'))


def run():
    try:
        with create_provider() as provider:
            print('NewAI 에이전트 리허설 · /reset 초기화 · /exit 종료')
            while True:
                line = input('나: ').strip()
                if line == '/exit':
                    break
                if line == '/reset':
                    provider.reset()
                elif line:
                    print('NewAI: ' + ''.join(provider.get_response(line)))
    except (KeyboardInterrupt, EOFError):
        return
    except RuntimeError as error:
        print(str(error))
