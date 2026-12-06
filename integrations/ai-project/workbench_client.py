"""The loopback connection never uses the operating system's web proxy."""
import http.client
import json
import re
import socket
from pathlib import Path
from threading import Event, Thread


class WorkbenchError(RuntimeError):
    def __init__(self, code):
        self.code = code
        messages = {'BUSY': '로컬 모델이 사용 중이에요. 잠시 뒤 다시 시도해 주세요.',
                    'MODEL_FILES': '선택한 모델 파일을 먼저 준비해 주세요.',
                    'AGENT': '이 연결의 에이전트를 저장한 뒤 공통 처리를 다시 시작해 주세요.',
                    'TIMEOUT': '처리 시간이 초과됐어요. 모델과 도구가 켜져 있는지 확인해 주세요.',
                    'VOICE_TOOLS': '선택한 에이전트의 음성 설정과 음성 도구를 확인해 주세요.',
                    'VOICE_FILES': 'Whisper와 Canora 파일을 먼저 준비해 주세요.',
                    'VOICE_STT_AUDIO': '음성 인식에 전달된 형식이 맞지 않아요. 마이크를 다시 골라 주세요.',
                    'VOICE_STT': '음성을 글로 바꾸지 못했어요. 다시 말하거나 글로 입력해 주세요.',
                    'VOICE_TTS': '답변을 소리로 바꾸지 못했어요. 음성 도구를 확인해 주세요.',
                    'RUNTIME_START': '로컬 음성 도구를 열 수 없어요. 먼저 실행 준비를 해 주세요.',
                    'PROVIDER_CONFIG': '제공자와 모델 설정을 확인해 주세요.',
                    'PROVIDER_REMOTE': '이 연결에 외부 전송을 따로 허용해야 해요.',
                    'PROVIDER_KEY': '이 연결의 키를 모델 연결 탭에서 입력해 주세요.',
                    'PROVIDER_AUTH': '제공자가 연결 권한을 확인하지 못했어요. 키와 모델 권한을 확인해 주세요.',
                    'PROVIDER_LIMIT': '모델 제공자의 사용 한도에 도달했어요. 잠시 뒤 다시 시도해 주세요.',
                    'PROVIDER_MODEL': '제공자에서 정확한 모델 이름을 찾지 못했어요.',
                    'PROVIDER_CONNECT': '모델 제공자에 연결하지 못했어요. 실행 상태와 주소를 확인해 주세요.',
                    'PROVIDER_RESPONSE': '모델 제공자가 사용 가능한 답을 보내지 않았어요.',
                    'EMPTY_ANSWER': '모델이 읽을 수 있는 답을 보내지 않았어요.',
                    'DISCONNECTED': 'NewAI 작업대에서 공통 처리를 시작하거나 연결을 다시 열어 주세요.',
                    'AUTH': '공통 처리를 다시 시작했어요. 이 연결을 닫고 다시 열어 주세요.',
                    'CUDA_INIT': 'NVIDIA CUDA를 초기화하지 못했어요. 드라이버와 실행 환경을 확인해 주세요.',
                    'CUDA_MEMORY': 'CUDA에서 메모리를 할당하지 못했어요. 더 작은 모델을 선택해 보세요.',
                    'CUDA_LOAD': 'CUDA로 모델을 올리지 못했어요. 모델 및 장치를 확인해 주세요.',
                    'CUDA_RUNTIME': 'CUDA 실행 중 오류가 났어요.'}
        super().__init__(messages.get(code, '모델이나 음성 도구를 실행하지 못했어요. 작업대에서 준비 상태를 확인해 주세요.'))


class Workbench:
    def __init__(self, ticket, client, agent=None):
        self.ticket, self.client, self.agent = Path(ticket), client, agent
        self.session_key = None

    def request(self, operation, *, cancel=None, started=None, progress=None, **fields):
        done = Event()
        if cancel is not None and cancel.is_set():
            raise InterruptedError()
        try:
            ticket = json.loads(self.ticket.read_text(encoding='utf-8'))
            port, key = ticket['port'], ticket['key']
            if type(port) is not int or not 0 < port < 65536 or not re.fullmatch('[a-f0-9]{64}', key):
                raise ValueError('invalid service ticket')
            if self.session_key is not None and self.session_key != key:
                raise WorkbenchError('AUTH')
            self.session_key = key
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
            try:
                connection.connect()
                sock = connection.sock
                sock.settimeout(270)
                if cancel is not None:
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
                report = started is not None or progress is not None
                if report:
                    fields['progress'] = True
                connection.request('POST', '/' + operation, json.dumps(dict(fields, client=self.client, agent=self.agent)),
                                   {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
                response = connection.getresponse()
                with response:
                    limit = 12 * 1024 * 1024
                    if report and response.getheader('Content-Type') == 'application/x-ndjson':
                        while True:
                            data = json.loads(response.readline(limit))
                            if not isinstance(data, dict) or data.get('state') not in ('queued', 'loading', 'processing'):
                                break
                            if cancel is not None and cancel.is_set():
                                raise InterruptedError()
                            if progress:
                                progress(data['state'])
                            if started and data['state'] == 'processing':
                                started()
                    else:
                        data = json.loads(response.read(limit))
            finally:
                done.set()
                connection.close()
        except (ValueError, OSError, KeyError, TypeError, http.client.HTTPException) as error:
            if cancel is not None and cancel.is_set():
                raise InterruptedError() from None
            raise WorkbenchError('TIMEOUT' if isinstance(error, TimeoutError) else 'DISCONNECTED') from None
        if cancel is not None and cancel.is_set():
            raise InterruptedError()
        if not isinstance(data, dict):
            raise WorkbenchError('INVALID')
        if response.status != 200 or 'value' not in data:
            code = data.get('error')
            if code == 'CANCELLED':
                raise InterruptedError()
            raise WorkbenchError(code if isinstance(code, str) else 'INVALID')
        return data['value']
