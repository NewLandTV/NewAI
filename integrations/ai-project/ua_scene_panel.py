"""Local SMD routes, transport controls, and an in-memory signal monitor."""
import base64
from copy import deepcopy
from pathlib import Path
import re
import textwrap
from time import perf_counter
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLineEdit,
                               QScrollArea, QVBoxLayout, QWidget)

from ua_config import check_model, endpoint
from ua_model_panel import ModelPicker, device_text, error_text
from ua_panel import Job, button, form_layout, label
from ua_scene import EXAMPLE, EXAMPLE_QUESTION, open_scene, save_scene, scene_text
from ua_scene_audio import SceneAudio


TRACKS = {'context': '가상 상황', 'input': '입력', 'stt': '음성 인식', 'model': '모델', 'display': '답변 화면',
          'tts': '음성 합성', 'speaker': '스피커'}
STATES = {'idle': '준비', 'off': '사용 안 함', 'waiting': '대기', 'processing': '처리 중', 'done': '완료',
          'failed': '실패', 'stopped': '중지', 'skipped': '미실행'}


class SignalBoard(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('signalBoard')
        board = QGridLayout(self)
        board.setContentsMargins(12, 9, 12, 9)
        board.setVerticalSpacing(1)
        board.addWidget(label('신호 모니터', 'sectionTitle'), 0, 0)
        board.addWidget(label('상태', 'note'), 0, 1)
        board.addWidget(label('경과', 'note'), 0, 2)
        board.setColumnStretch(0, 2)
        board.setColumnStretch(1, 1)
        self.turn = {}
        self.cells = {}
        for row, (key, title) in enumerate(TRACKS.items(), 1):
            name, state, time = label(title, 'track'), label('', 'trackState'), label('', 'trackTime')
            for column, cell in enumerate((name, state, time)):
                board.addWidget(cell, row, column)
            self.cells[key] = name, state, time
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.render)
        self.clear()

    def clear(self):
        self.turn = {key: ('idle', None, 0) for key in TRACKS}
        self.cells['input'][0].setText('입력')
        self.render()

    def begin(self, mode, enabled):
        self.turn = {key: ('waiting' if key in enabled else 'off', None, 0) for key in TRACKS}
        self.cells['input'][0].setText({'mic': '입력 / 마이크', 'text': '입력 / 텍스트', 'play': '입력'}[mode])
        self.render()

    def mark(self, key, state):
        previous, stamp, elapsed = self.turn[key]
        if previous == state and stamp is not None:
            return
        now = perf_counter()
        if state in ('waiting', 'processing'):
            if stamp is not None:
                elapsed += now - stamp
            self.turn[key] = state, now, elapsed
        else:
            self.turn[key] = state, None, elapsed + (0 if stamp is None else now - stamp)
        self.render()

    def finish(self):
        for key, (state, stamp, _) in self.turn.items():
            if state == 'waiting' and stamp is None:
                self.turn[key] = 'skipped', None, 0
        self.render()

    def render(self):
        now = perf_counter()
        running = False
        for key, (state, stamp, elapsed) in self.turn.items():
            _, status, time = self.cells[key]
            if status.property('phase') != state:
                status.setText(STATES[state])
                status.setAccessibleName(f'{TRACKS[key]}: {STATES[state]}')
                status.setProperty('phase', state)
                status.style().unpolish(status)
                status.style().polish(status)
            if stamp is not None:
                elapsed += now - stamp
                running = True
            measured = stamp is not None or state in ('done', 'failed', 'stopped')
            duration = '< 1 ms' if elapsed < .001 else f'{round(elapsed * 1000):,} ms' if elapsed < 1 else f'{elapsed:.1f}초'
            time.setText(duration if measured else '–')
            time.setAccessibleName(f'{TRACKS[key]} 경과: {duration}' if measured else f'{TRACKS[key]} 경과: 해당 없음')
        if running and not self.timer.isActive():
            self.timer.start()
        elif not running and self.timer.isActive():
            self.timer.stop()


class ScenePanel:
    def __init__(self, studio, layout, form, footer, *, audio_factory=SceneAudio):
        self.studio = studio
        self.scroll = footer.parentWidget().findChild(QScrollArea)
        self.job = Job(studio)
        self.audio = audio_factory(studio)
        self.mode = self.stage = self.snapshot = self.retry_mode = None
        self.answer = ''
        self.closing = False

        self.name = QLineEdit()
        self.name.setAccessibleName('SMD 장면 이름')
        self.name.setMaxLength(64)
        form.addRow('장면 이름', self.name)
        files = QHBoxLayout()
        layout.addLayout(files)
        self.open_button = button(files, '장면 열기', self.choose_file)
        self.save_button = button(files, '장면 저장', self.choose_save)
        self.example_button = button(files, '공방 예제', self.example)

        self.routing = QWidget()
        config = form_layout()
        config.setContentsMargins(6, 6, 6, 6)
        self.routing.setLayout(config)
        self.virtual = QCheckBox('가상 상황을 모델에 연결')
        self.description = QLineEdit()
        self.description.setMaxLength(360)
        self.description.setAccessibleName('가상 상황 설명')
        self.description.setPlaceholderText('예: 공방에서 블록 모형을 조립 중입니다.')
        config.addRow(self.virtual)
        config.addRow('가상 상황', self.description)
        self.model = ModelPicker()
        config.addRow(self.model)
        self.use_mic = QCheckBox('마이크 입력 연결')
        self.mic = QComboBox()
        self.mic.setAccessibleName('이 컴퓨터의 마이크')
        self.use_speaker = QCheckBox('스피커 출력 연결')
        self.speaker = QComboBox()
        self.speaker.setAccessibleName('이 컴퓨터의 스피커')
        config.addRow(self.use_mic)
        config.addRow('이 PC의 마이크', self.mic)
        config.addRow(self.use_speaker)
        config.addRow('이 PC의 스피커', self.speaker)
        self.devices_note = label('장면에는 마이크·스피커 연결 여부만 저장해요. 개인정보와 키는 가상 상황에 넣지 마세요.', 'note')
        config.addRow(self.devices_note)
        self.prepare_button = button(config, '장면 모델·음성 도구 준비', lambda: self.action(self.prepare))
        self.route_button = button(layout, '모델·입출력 선택', self.toggle_routes)
        self.route_button.setCheckable(True)
        self.route_button.setAccessibleDescription('가상 상황, 모델과 장치 선택을 열거나 접어요.')
        layout.addWidget(self.routing)
        self.routing.hide()
        self.route_summary = label('', 'note')
        layout.addWidget(self.route_summary)

        self.board = SignalBoard()
        layout.addWidget(self.board)
        answer_layout = QHBoxLayout()
        answer_layout.addWidget(label('답변', 'sectionTitle'), 1)
        self.read = button(answer_layout, '스피커로 읽기', self.speak)
        layout.addLayout(answer_layout)
        self.output = label('답변은 여기에 표시돼요. 스피커로 읽기는 직접 누를 때만 재생해요.', 'readout')
        self.output.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.output.setAccessibleName('장면에서 받은 답변')
        layout.addWidget(self.output)
        layout.addStretch()

        composer = QWidget()
        controls = QVBoxLayout(composer)
        controls.setContentsMargins(18, 3, 18, 6)
        footer.addWidget(composer)
        self.question = QLineEdit()
        self.question.setAccessibleName('장면에 보낼 질문')
        self.question.setPlaceholderText(f'예: {EXAMPLE_QUESTION}')
        self.question.setMaxLength(420)
        self.question.returnPressed.connect(lambda: self.ask('text'))
        controls.addWidget(self.question)
        transport = QHBoxLayout()
        controls.addLayout(transport)
        self.send = button(transport, '텍스트 보내기', lambda: self.ask('text'), primary=True)
        self.listen = button(transport, '마이크로 듣기 (최대 5초)', lambda: self.ask('mic'))
        self.stop_button = button(transport, '실행 중지', self.stop)
        self.retry_button = button(transport, '다시 시도', self.retry)
        self.status = label('', 'note')
        self.status.setAccessibleName('장면 실행 상태')
        controls.addWidget(self.status)
        self.mic.currentIndexChanged.connect(self.refresh_controls)
        self.speaker.currentIndexChanged.connect(self.refresh_controls)
        self.use_mic.toggled.connect(self.refresh_controls)
        self.use_speaker.toggled.connect(self.refresh_controls)
        self.virtual.toggled.connect(self.refresh_controls)
        self.model.changed.connect(self.refresh_controls)
        self.audio.devices_changed.connect(self.refresh_devices)
        self.load(EXAMPLE, details=False)
        self.status.setText('글로 바로 시험해 볼 수 있어요. 예제 질문은 입력 칸에 표시돼요.')

    @property
    def busy(self):
        return self.mode is not None or self.job.busy

    def action(self, operate):
        try:
            operate()
        except (RuntimeError, OSError, ValueError) as error:
            self.status.setText(str(error) if isinstance(error, RuntimeError) else '장면을 저장하지 못했어요. 저장 위치와 접근 권한을 확인해 주세요.')

    def refresh_models(self):
        self.model.configure(self.studio.config['providers'], self.studio.model_panel.catalogs)
        self.refresh_controls()

    def refresh_devices(self, *, reset=False):
        for capture, picker in ((True, self.mic), (False, self.speaker)):
            selected = None if reset else picker.currentData()
            id_ = selected.id() if selected is not None else None
            picker.blockSignals(True)
            picker.clear()
            picker.addItem('장치 선택', None)
            choice = 0
            for i, device in enumerate(self.audio.devices(capture), 1):
                picker.addItem(device.description(), device)
                if device.id() == id_:
                    choice = i
            picker.setCurrentIndex(choice)
            picker.blockSignals(False)
        self.refresh_controls()

    def refresh_controls(self, *_):
        mic, speaker = self.use_mic.isChecked(), self.use_speaker.isChecked()
        form = self.routing.layout()
        form.setRowVisible(self.description, self.virtual.isChecked())
        form.setRowVisible(self.mic, mic)
        form.setRowVisible(self.speaker, speaker)
        model = self.model.preset.currentText() if self.model.provider.currentData() == 'builtin' else (
            self.model.model.currentText() or '모델 이름을 골라 주세요')
        kind = self.model.provider.currentText()
        used = ['텍스트', *(['마이크'] if mic else [])]
        outputs = ['화면', *(['스피커(수동)'] if speaker else [])]
        if entry := self.model.providers.get(self.model.provider.currentData()):
            url, local = endpoint(entry)
            if not local:
                kind += f' · 외부 전송: {urlsplit(url).netloc}' if entry.get('allow_remote') else ' · 외부 전송 꺼짐'
        self.route_summary.setText(f'{" + ".join(used)}  →  {model}  →  {" + ".join(outputs)}' +
                                   (f'\n{kind}' if self.model.provider.currentData() != 'builtin' else ''))
        missing = [(title, picker.count()) for title, selected, picker in [('마이크', mic, self.mic), ('스피커', speaker, self.speaker)]
                   if selected and picker.currentData() is None]
        if missing:
            detail = ' · '.join(f'{title} {"선택 필요" if count > 1 else "사용 가능 장치 없음"}' for title, count in missing)
            self.devices_note.setText(f'{detail}. 장치를 꽂거나 권한을 확인해 주세요. 실제 선택은 저장하지 않아요.')
        else:
            self.devices_note.setText('장치 선택은 파일에 저장하지 않아요. 가상 상황에는 개인정보나 키를 넣지 마세요.')
        busy = self.busy
        for widget in (self.name, self.open_button, self.save_button, self.example_button, self.routing, self.question, self.send):
            widget.setEnabled(not busy)
        self.listen.setEnabled(not busy and mic)
        self.read.setEnabled(not busy and speaker and bool(self.answer))
        running = self.mode is not None
        self.send.setVisible(not running)
        self.listen.setVisible(not running)
        self.stop_button.setVisible(running)
        self.retry_button.setVisible(not busy and self.retry_mode is not None)
        self.retry_button.setText({'mic': '마이크 다시 듣기', 'play': '다시 읽기'}.get(self.retry_mode, '다시 시도'))

    def toggle_routes(self, *_):
        self.routing.setVisible(self.route_button.isChecked())

    def reveal(self, widget):
        def position():
            if not self.closing and self.scroll.isVisible():
                self.scroll.ensureWidgetVisible(widget, 0, 10)
        QTimer.singleShot(0, self.studio, position)

    def choose_file(self):
        path = QFileDialog.getOpenFileName(self.studio, 'SMD 장면 열기', filter='SMD 장면 (*.smd)')[0]
        if path:
            self.action(lambda: self.load_file(Path(path)))

    def choose_save(self):
        dialog = QFileDialog(self.studio, 'SMD 장면 저장')
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter('SMD 장면 (*.smd)')
        dialog.setDefaultSuffix('smd')
        if dialog.exec():
            self.action(lambda: self.save_file(Path(dialog.selectedFiles()[0])))
        dialog.deleteLater()

    def load_file(self, path):
        if not self.busy:
            self.load(open_scene(path))
            self.status.setText('장면 구성만 열었어요. 모델과 장치를 확인한 뒤 실행할 입력을 선택하세요.')

    def draft(self):
        return {'schema': 1, 'name': self.name.text().strip(), 'model': self.model.choice(),
                'virtual': {'enabled': self.virtual.isChecked(), 'description': self.description.text().strip()},
                'routing': {'microphone': self.use_mic.isChecked(), 'speaker': self.use_speaker.isChecked()}}

    def save_file(self, path):
        if not self.busy:
            save_scene(path, self.draft())
            self.status.setText('장면 구성만 저장했어요. 대화와 장치 선택은 저장하지 않았어요.')

    def example(self):
        if not self.busy:
            self.load(EXAMPLE)
            self.status.setText('유아의 공방 예제를 열었어요. 가상 상황을 켜고 끄며 답을 비교해 보세요.')

    def load(self, scene, *, details=True):
        self.name.setText(scene['name'])
        self.virtual.setChecked(scene['virtual']['enabled'])
        self.description.setText(scene['virtual']['description'])
        self.model.configure(self.studio.config['providers'], self.studio.model_panel.catalogs, scene['model'])
        self.use_mic.setChecked(scene['routing']['microphone'])
        self.use_speaker.setChecked(scene['routing']['speaker'])
        self.refresh_devices(reset=True)
        self.board.clear()
        self.question.clear()
        self.answer, self.retry_mode = '', None
        self.output.setText('새 장면의 답변은 여기에 표시돼요.')
        self.route_button.setChecked(details)
        self.toggle_routes()
        self.scroll.verticalScrollBar().setValue(0)
        self.refresh_controls()

    def prepare(self):
        choice = self.model.choice()
        check_model(choice, self.studio.config['providers'])
        self.studio.prepare_scene(choice['id'] if choice['provider'] == 'builtin' else None,
                                  self.use_mic.isChecked() or self.use_speaker.isChecked())

    def ask(self, mode):
        if self.busy or self.closing or (mode == 'mic' and not self.use_mic.isChecked()):
            return
        self.studio.sync_settings()
        use_context = self.virtual.isChecked()
        self.mode, self.stage, self.retry_mode, self.answer = mode, None, None, ''
        self.output.setText('이 실행에서 받은 답변만 표시해요.')
        self.board.begin(mode, {'input', 'model', 'display', *(['context'] if use_context else []), *(['stt'] if mode == 'mic' else [])})
        self.refresh_controls()
        self.reveal(self.board)
        self.stage = 'context' if use_context else 'model'
        try:
            context = ''
            if use_context:
                self.board.mark('context', 'processing')
                context = self.description.text().strip()
                scene_text(context, 360, required=True)
                self.board.mark('context', 'done')
            self.stage = 'model'
            choice = self.model.choice()
            check_model(choice, self.studio.config['providers'])
            entry = deepcopy(self.studio.config['providers'].get(choice['provider']))
            self.snapshot = self.studio.model_request(choice, entry, scene=context), entry
            self.status.setText('입력을 받는 중이에요.')
            self.stage = 'input'
            self.board.mark('input', 'processing')
            if mode == 'mic':
                self.status.setText('선택한 마이크만 최대 5초 사용해요. 중지하면 음성을 버려요.')
                self.audio.capture(self.mic.currentData(), self.recorded)
            else:
                self.submit(self.question.text().strip() or EXAMPLE_QUESTION)
        except (RuntimeError, OSError, ValueError) as error:
            self.fail(error_text(error, None) if isinstance(error, RuntimeError) else '입력이나 장치를 확인해 주세요.')

    def recorded(self, pcm, error):
        if self.mode != 'mic' or self.stage != 'input':
            return
        if error:
            self.fail(error)
            return
        self.board.mark('input', 'done')
        self.request('stt', 'stt', {'pcm': base64.b64encode(pcm).decode('ascii')}, self.transcribed)

    def transcribed(self, text):
        if not isinstance(text, str) or not text.strip():
            self.fail('말을 알아듣지 못했어요. 마이크를 다시 시험하거나 글로 입력해 주세요.')
            return
        self.board.mark('stt', 'done')
        self.submit(text.strip()[:420])

    def submit(self, question):
        if self.mode == 'text':
            self.board.mark('input', 'done')
        fields, entry = self.snapshot
        self.request('model', 'answer', {**fields, 'prompt': question}, self.answered, entry=entry)

    def request(self, track, op, fields, receive, *, entry=None):
        self.stage = track
        self.board.mark(track, 'waiting')
        self.status.setText(f'{TRACKS[track]} 단계의 차례를 기다려요.')
        try:
            connect = self.studio.scene_client()
        except (RuntimeError, OSError):
            self.fail('공통 처리를 열지 못했어요. 실행 준비에서 Node.js와 연결 도구를 확인해 주세요.')
            return

        def work(cancel, started):
            client = connect(cancel)
            if op == 'tts':
                audio = bytearray()
                for part in fields['parts']:
                    data = client.request('tts', cancel=cancel, started=started, text=part)
                    audio.extend(base64.b64decode(data, validate=True))
                    if len(audio) > 11_520_000:
                        raise RuntimeError('답변 음성이 너무 길어요. 더 짧은 답변을 받아 주세요.')
                if not audio or len(audio) % 4:
                    raise RuntimeError('쓸 수 있는 합성 음성을 받지 못했어요. 음성 도구를 확인해 주세요.')
                return bytes(audio)
            return client.request(op, cancel=cancel, started=started, **fields)

        def started():
            self.board.mark(track, 'processing')
            self.status.setText(f'{TRACKS[track]} 처리 중이에요.')

        def done(state, value):
            if self.mode is None or self.closing:
                self.refresh_controls()
                return
            if state == 'stopped':
                self.stop()
            elif state == 'failed':
                self.fail(error_text(value, entry))
            else:
                receive(value)

        self.job.start(work, done, progress=started)

    def answered(self, result):
        answer = result.get('text') if isinstance(result, dict) else None
        if not isinstance(answer, str) or not answer.strip():
            self.fail('사용할 수 있는 답변이 없어요. 모델과 질문을 확인해 주세요.')
            return
        self.board.mark('model', 'done')
        self.stage = 'display'
        self.board.mark('display', 'processing')
        self.answer = answer
        self.output.setText(answer)
        self.board.mark('display', 'done')
        note = '답변을 화면에 표시했어요.' if result['generated'] else '모델 생성 대신 작업대 안내를 표시했어요.'
        if 'device' in result:
            note += ' ' + device_text(result)
        self.end(note)
        self.reveal(self.output)

    def speak(self):
        if self.busy or not self.answer or not self.use_speaker.isChecked():
            return
        self.mode, self.stage, self.retry_mode = 'play', 'speaker', None
        self.board.begin('play', {'tts', 'speaker'})
        self.refresh_controls()
        self.speaker_device = self.speaker.currentData()
        try:
            self.audio.require_device(self.speaker_device, False)
            cleaned = re.sub(r'https?://\S+|[`*_#~]', '', self.answer)
            parts = textwrap.wrap(cleaned, width=116)
            if not parts:
                self.stage = 'tts'
                raise RuntimeError('읽을 수 있는 문장이 없어요. 새 답변을 받아 주세요.')
            self.request('tts', 'tts', {'parts': parts}, self.play)
        except (RuntimeError, OSError) as error:
            self.fail(str(error) if isinstance(error, RuntimeError) else '스피커를 열 수 없어요. 장치를 다시 골라 주세요.')

    def play(self, pcm):
        self.board.mark('tts', 'done')
        self.stage = 'speaker'
        self.board.mark('speaker', 'processing')
        self.status.setText('선택한 스피커로 재생 중이에요.')

        def played(_, error):
            if self.mode != 'play' or self.stage != 'speaker':
                return
            if error:
                self.fail(error)
            else:
                self.board.mark('speaker', 'done')
                self.end('스피커 재생을 마쳤어요. 답변은 화면에서 볼 수 있어요.')

        try:
            self.audio.play(self.speaker_device, pcm, played)
        except (RuntimeError, OSError, ValueError) as error:
            self.fail(str(error) if isinstance(error, RuntimeError) else '스피커 음성 형식을 사용할 수 없어요. 다른 장치를 골라 주세요.')

    def fail(self, reason):
        self.board.mark(self.stage, 'failed')
        self.retry_mode = self.mode
        self.end(f'{TRACKS[self.stage]} 실패 · {reason}')

    def end(self, message):
        self.mode = self.stage = self.snapshot = None
        self.speaker_device = None
        self.board.finish()
        self.status.setText(message)
        self.refresh_controls()

    def stop(self):
        self.job.stop()
        self.audio.stop()
        if self.mode is not None:
            self.board.mark(self.stage, 'stopped')
            self.retry_mode = self.mode
            self.end('중지했어요. 뒤의 단계는 실행하지 않아요.')

    def retry(self):
        if self.retry_mode == 'play':
            self.speak()
        elif self.retry_mode:
            self.ask(self.retry_mode)

    def close(self):
        self.closing = True
        self.stop()
        self.board.clear()
        self.question.clear()
        self.answer = ''
        self.output.clear()
        self.audio.close()
