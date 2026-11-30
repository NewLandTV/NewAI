"""The loopback connection never uses the operating system's web proxy."""
import http.client
import json
import re
from pathlib import Path


class Workbench:
    def __init__(self, ticket, client, agent=None):
        self.ticket, self.client, self.agent = Path(ticket), client, agent
        self.session_key = None

    def request(self, operation, **fields):
        try:
            ticket = json.loads(self.ticket.read_text(encoding='utf-8'))
            port, key = ticket['port'], ticket['key']
            if type(port) is not int or not 0 < port < 65536 or not re.fullmatch('[a-f0-9]{64}', key):
                raise ValueError('invalid service ticket')
            if self.session_key is not None and self.session_key != key:
                raise RuntimeError('공통 처리를 다시 시작했어요. 이 연결을 닫고 다시 열어 주세요.')
            self.session_key = key
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=270)
            try:
                connection.request('POST', '/' + operation, json.dumps(dict(fields, client=self.client, agent=self.agent)),
                                   {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
                response = connection.getresponse()
                data = json.loads(response.read(12 * 1024 * 1024))
            finally:
                connection.close()
        except (ValueError, OSError, KeyError, TypeError, http.client.HTTPException):
            raise RuntimeError('NewAI 작업대에서 공통 처리를 시작해 주세요. 이미 켰다면 연결을 다시 확인해 주세요.') from None
        if response.status != 200:
            errors = {'BUSY': '로컬 모델이 사용 중이에요. 잠시 뒤 다시 시도해 주세요.',
                      'MODEL_FILES': '선택한 모델 파일을 먼저 준비해 주세요.',
                      'AGENT': '이 연결의 에이전트를 저장한 뒤 공통 처리를 다시 시작해 주세요.',
                      'TIMEOUT': '답을 만드는 시간이 초과됐어요.',
                      'VOICE_TOOLS': '선택한 에이전트의 음성 설정과 음성 도구를 확인해 주세요.'}
            raise RuntimeError(errors.get(data.get('error'), '모델이나 음성 도구를 실행하지 못했어요. 작업대에서 준비 상태를 확인해 주세요.'))
        return data['value']
