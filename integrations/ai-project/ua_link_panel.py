"""Visible opt-in pairing and a real loopback test, without any target folder access."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QLineEdit
from pathlib import Path

from install import install
from ua_config import check_model, endpoint
from ua_local_link import ADDRESS, LocalLink, request
from ua_panel import Job, button, label


class LinkPanel:
    def __init__(self, studio, layout, form, footer):
        self.studio = studio
        self.link = None
        self.job = Job(studio)
        self.address = QLineEdit()
        self.address.setReadOnly(True)
        self.address.setAccessibleName('Ai-project 로컬 연결 주소')
        self.address.setPlaceholderText('연결을 열면 주소가 표시돼요')
        form.addRow('연결 주소', self.address)
        self.state = label('연결이 꺼져 있어요. 준비된 외부 프로그램에만 이 주소와 코드를 건네세요.', 'readout')
        layout.addWidget(self.state)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.copy = button(controls, '이번 연결 코드 복사', self.copy_code)
        self.check = button(controls, '연결 응답 확인', lambda: self.try_link())
        self.copy.setEnabled(False)
        self.check.setEnabled(False)
        layout.addWidget(label('이 연결은 내장 모델이나 같은 PC의 모델과 글만 주고받아요. Ai-project 폴더에는 아무것도 넣지 않아요.', 'note'))
        self.prompt = QLineEdit()
        self.prompt.setMaxLength(420)
        self.prompt.setAccessibleName('Ai-project 연결 시험 질문')
        self.prompt.setPlaceholderText('예: 공방에서 쓸 조명을 하나 골라 주세요.')
        layout.addWidget(self.prompt)
        self.talk = button(layout, '시험 연결로 질문 보내기', lambda: self.try_link(talk=True))
        self.talk.setEnabled(False)
        self.prompt.returnPressed.connect(self.talk.click)
        self.reply = label('여기서 연결과 답을 시험할 수 있어요. 실제 Ai-project가 붙었다는 뜻은 아니에요.', 'note')
        layout.addWidget(self.reply)
        self.toggle = button(footer, '이 PC에서 연결 열기', lambda: studio.call(self.toggle_link), primary=True)
        layout.addWidget(label('선택 사항 · Ai-project CLI 진행', 'sectionTitle'))
        layout.addWidget(label('명령을 추가한 뒤 출력·진행석에서 CLI 진행을 선택하고 연결을 시작하세요. Ai-project 콘솔의 /run newai_broadcast에서 이번 연결 코드를 입력해요. 기존 파일과 DLL은 바뀌지 않아요.', 'note'))
        button(layout, 'Ai-project에 CLI 명령 추가…', self.install_console)
        self.install_state = label('', 'note')
        layout.addWidget(self.install_state)
        layout.addStretch()
        self.timer = QTimer(studio)
        self.timer.setInterval(350)
        self.timer.timeout.connect(self.refresh)

    def install_console(self):
        folder = QFileDialog.getExistingDirectory(self.studio, 'Ai-project 최상위 폴더 선택')
        if not folder:
            return
        try:
            install(Path(folder), broadcast_cli=True)
        except (ValueError, FileExistsError) as error:
            self.install_state.setText(str(error))
        except OSError:
            self.install_state.setText('명령을 추가하지 못했어요. 폴더의 쓰기 권한을 확인해 주세요.')
        else:
            self.install_state.setText('명령을 준비했어요. 출력·진행석에서 이번 연결의 CLI 진행을 선택하세요.')

    def toggle_link(self):
        if self.link:
            self.close()
            return
        config = self.studio.save()
        chosen = next((agent.get('model', {}) for agent in config['agents'] if agent['id'] == config['ai_agent']),
                      config['ua_model'] if config['ai_agent'] == 'ua' else {})
        model = check_model(chosen or {'provider': 'builtin', 'id': config['preset'], 'device': 'cpu'}, config['providers'])
        provider = model.get('provider', 'builtin')
        if provider != 'builtin' and not endpoint(config['providers'][provider])[1]:
            raise RuntimeError('이 연결은 이 PC의 모델만 지원해요. 내장 모델이나 같은 PC의 모델을 선택해 주세요.')
        connect = self.studio.service_client('ai-project', snapshot=config)

        def answer(text, history, cancel):
            return connect(cancel).request('answer', prompt=text, history=history, local_only=True, cancel=cancel)

        self.link = LocalLink(answer)
        self.reply.setText('외부 프로그램에서 연결할 수 있어요. 여기서는 시험용 연결을 따로 확인해요.')
        self.address.setText(f'http://{ADDRESS}:{self.link.port}')
        self.toggle.setText('연결 닫기')
        self.timer.start()
        self.refresh()

    def refresh(self):
        up = self.link is not None
        self.copy.setEnabled(up)
        self.check.setEnabled(up and not self.job.busy)
        self.talk.setEnabled(up and not self.job.busy)
        if self.link:
            self.state.setText('연결 응답을 확인했어요. 상대 프로그램에서 또는 여기서 시험했을 수 있어요.' if self.link.contacted.is_set()
                               else '연결을 열었어요. 상대 프로그램이나 시험 화면의 첫 요청을 기다려요.')

    def copy_code(self):
        if self.link:
            QApplication.clipboard().setText(self.link.token)
            self.reply.setText('이번 연결 코드를 복사했어요. 공개 채팅이나 방송 화면에는 붙여 넣지 마세요.')

    def try_link(self, *, talk=False):
        if not self.link or self.job.busy:
            return
        origin = self.link
        text = self.prompt.text().strip() if talk else None
        if talk and not text:
            self.reply.setText('시험 질문을 입력해 주세요.')
            return
        port, key = origin.port, origin.token
        self.reply.setText('시험 답을 기다리고 있어요…' if talk else '연결을 확인하고 있어요…')

        def done(state, response):
            self.refresh()
            if self.link is not origin:
                return
            if state == 'done':
                self.reply.setText('시험 답변: ' + response['text'] if talk else '같은 PC에서 연결 응답을 받았어요.')
            elif state == 'failed':
                self.reply.setText(str(response))

        self.job.start(lambda _cancel, _: request(port, key, path='/v1/dialogue' if talk else '/v1/status', text=text), done)
        self.refresh()

    def close(self):
        self.job.stop()
        self.timer.stop()
        if self.link:
            token = self.link.token
            clipboard = QApplication.clipboard()
            if token and clipboard.text() == token:
                clipboard.clear()
            self.link.close()
            self.link = None
        self.address.clear()
        self.prompt.clear()
        self.state.setText('연결이 꺼져 있어요. 이전 연결 코드로는 대화할 수 없어요.')
        self.reply.setText('연결을 다시 열면 새 코드가 생겨요.')
        self.toggle.setText('이 PC에서 연결 열기')
        self.refresh()
