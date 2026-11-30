"""The loopback connection never uses the operating system's web proxy."""
import http.client
import json
import re
import socket
from pathlib import Path
from threading import Event, Thread


class Workbench:
    def __init__(self, ticket, client, agent=None):
        self.ticket, self.client, self.agent = Path(ticket), client, agent
        self.session_key = None

    def request(self, operation, *, cancel=None, **fields):
        done = Event()
        if cancel is not None and cancel.is_set():
            raise InterruptedError()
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
                if cancel is not None:
                    connection.connect()
                    sock = connection.sock

                    def interrupt():
                        while not done.wait(.05):
                            if cancel.is_set():
                                try:
                                    sock.shutdown(socket.SHUT_RDWR)
                                except OSError:
                                    pass
                                return

                    Thread(target=interrupt, daemon=True).start()
                    if cancel.is_set():
                        raise InterruptedError()
                connection.request('POST', '/' + operation, json.dumps(dict(fields, client=self.client, agent=self.agent)),
                                   {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
                response = connection.getresponse()
                with response:
                    data = json.loads(response.read(12 * 1024 * 1024))
            finally:
                done.set()
                connection.close()
        except (ValueError, OSError, KeyError, TypeError, http.client.HTTPException):
            if cancel is not None and cancel.is_set():
                raise InterruptedError() from None
            raise RuntimeError('NewAI 작업대에서 공통 처리를 시작해 주세요. 이미 켰다면 연결을 다시 확인해 주세요.') from None
        if cancel is not None and cancel.is_set():
            raise InterruptedError()
        if response.status != 200:
            errors = {'BUSY': '로컬 모델이 사용 중이에요. 잠시 뒤 다시 시도해 주세요.',
                      'MODEL_FILES': '선택한 모델 파일을 먼저 준비해 주세요.',
                      'AGENT': '이 연결의 에이전트를 저장한 뒤 공통 처리를 다시 시작해 주세요.',
                      'TIMEOUT': '답을 만드는 시간이 초과됐어요.',
                      'VOICE_TOOLS': '선택한 에이전트의 음성 설정과 음성 도구를 확인해 주세요.',
                      'VOICE_FILES': 'Whisper와 Canora 파일을 먼저 준비해 주세요.',
                      'PROVIDER_CONFIG': '에이전트의 제공자 이름과 모델 설정을 확인해 주세요.',
                      'PROVIDER_REMOTE': '이 연결은 외부 전송 허용과 HTTPS 주소가 필요해요.',
                      'PROVIDER_KEY': '공통 처리를 실행한 환경에 지정한 모델 키가 없어요.',
                      'PROVIDER_AUTH': '모델 제공자가 이 연결의 권한을 확인하지 못했어요.',
                      'PROVIDER_LIMIT': '모델 제공자의 사용 한도에 도달했어요. 잠시 뒤 다시 시도해 주세요.',
                      'PROVIDER_MODEL': '제공자에서 정확한 모델 ID를 찾지 못했어요.',
                      'PROVIDER_CONNECT': '모델 제공자에 연결하지 못했어요. 실행 상태와 주소를 확인해 주세요.',
                      'PROVIDER_RESPONSE': '모델 제공자가 사용 가능한 답을 보내지 않았어요.',
                      'CUDA_INIT': 'NVIDIA CUDA를 초기화하지 못했어요. 드라이버와 실행 환경을 확인해 주세요.',
                      'CUDA_MEMORY': 'CUDA에서 메모리를 할당하지 못했어요. 더 작은 모델을 선택해 보세요.',
                      'CUDA_LOAD': 'CUDA로 모델을 올리지 못했어요. 모델 및 장치를 확인해 주세요.',
                      'CUDA_RUNTIME': 'CUDA 실행 중 오류가 났어요.'}
            raise RuntimeError(errors.get(data.get('error'), '모델이나 음성 도구를 실행하지 못했어요. 작업대에서 준비 상태를 확인해 주세요.'))
        return data['value']
