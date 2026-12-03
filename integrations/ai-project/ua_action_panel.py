"""Local UA dialogue and the operator's action review surface."""
from collections import deque
from time import monotonic

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QVBoxLayout)

from ua_actions import LABELS, NOTES, SOURCE, detect
from ua_config import endpoint
from ua_panel import Job, button, label
from ua_vts import MESSAGES


ROLE = Qt.ItemDataRole.UserRole


class ActionPanel:
    def __init__(self, studio, layout, form, _footer):
        self.studio = studio
        self.job = Job(studio)
        self.history = deque(maxlen=3)
        self.last = 0.
        self.model = ''
        self.latest_catalog = ('', {}, False)
        self.auto_kind = None

        self.chat = QPlainTextEdit()
        self.chat.setReadOnly(True)
        self.chat.setAccessibleName('유아와 나눈 로컬 대화')
        self.chat.setPlaceholderText('답은 이 창에서만 보여요. 행동 감지만 먼저 연습해도 돼요.')
        self.chat.setFixedHeight(90)
        form.addRow(self.chat)
        self.text = QLineEdit()
        self.text.setMaxLength(420)
        self.text.setAccessibleName('유아에게 보낼 말')
        self.text.setPlaceholderText('예: 유아, 고개를 좌우로 흔들어 줘')
        form.addRow('유아에게 보낼 말', self.text)
        row = QHBoxLayout()
        form.addRow(row)
        self.send = button(row, '유아에게 보내기', lambda: studio.call(self.ask), primary=True)
        button(row, '대화 초기화', self.reset_chat)
        self.text.returnPressed.connect(self.send.click)
        self.chat_state = label('이 대화는 방송·디스코드에 나오지 않아요.', 'note')
        form.addRow(self.chat_state)

        flow = QFrame()
        flow.setObjectName('actionFlow')
        track = QVBoxLayout(flow)
        track.setContentsMargins(12, 10, 12, 10)
        track.addWidget(label('행동 신호 · 감지 / 검토 / 실행', 'sectionTitle'))
        switches = QHBoxLayout()
        track.addLayout(switches)
        self.detect = QCheckBox('행동 감지')
        self.execute = QCheckBox('동작 실행')
        switches.addWidget(self.detect)
        switches.addWidget(self.execute)
        switches.addStretch()
        self.motion = button(switches, 'VTube Studio 시험 연결', lambda: studio.call(studio.toggle_motion))
        self.note = label('감지를 켠 뒤 동작 요청을 써 보세요.', 'readout')
        track.addWidget(self.note)
        self.motion_status = label('VTube Studio를 연결하지 않았어요.', 'note')
        check = QHBoxLayout()
        track.addLayout(check)
        check.addWidget(self.motion_status, 1)
        button(check, '입력한 말에서 행동 시험', self.test_text)
        self.queue = QListWidget()
        self.queue.setAccessibleName('실행 차례를 기다리는 행동')
        self.queue.setFixedHeight(90)
        self.queue.hide()
        track.addWidget(self.queue)
        self.queue_empty = label('승인할 동작이 아직 없어요.', 'note')
        track.addWidget(self.queue_empty)
        review = QHBoxLayout()
        track.addLayout(review)
        self.approve = button(review, '선택한 동작 승인', lambda: self.decide(True))
        self.skip = button(review, '건너뛰기', lambda: self.decide(False))
        review.addStretch()
        button(track, '시청자 대기 안내 복사', self.copy_notice)
        layout.addWidget(flow)

        track.addWidget(label('자동 동작은 방송 중에만 열 수 있어요. 유아 발화와 로컬 시험은 직접 승인해요.', 'note'))
        automation = QHBoxLayout()
        track.addLayout(automation)
        self.auto_choice = QComboBox()
        self.auto_choice.setAccessibleName('이번 방송 동안 시청자에게 허용할 한 가지 동작')
        for key, name in LABELS.items():
            self.auto_choice.addItem(name, key)
        automation.addWidget(self.auto_choice, 1)
        self.auto_button = button(automation, '선택한 동작 자동 허용', self.toggle_auto)

        layout.addWidget(label('VTube Studio 단축 동작', 'sectionTitle'))
        layout.addWidget(label('!spin과 !rainbow는 연결한 모델의 동작만 사용해요. 고개 움직임은 FaceAngleX 입력을 써요.', 'note'))
        self.effects = {}
        for key in ('spin', 'rainbow'):
            box = QComboBox()
            box.setAccessibleName(f'{LABELS[key]}에 쓸 단축 동작')
            pair = QHBoxLayout()
            pair.addWidget(label('!' + key))
            pair.addWidget(box, 1)
            layout.addLayout(pair)
            self.effects[key] = box
        mapping = QHBoxLayout()
        layout.addLayout(mapping)
        self.reload_keys = button(mapping, '현재 모델의 동작 읽기', lambda: studio.send_action({'op': 'catalog'}))
        self.save_keys = button(mapping, '동작 연결 저장', lambda: studio.call(self.save_bindings))
        layout.addStretch()
        self.detect.toggled.connect(self.configure)
        self.execute.toggled.connect(self.configure)
        self.queue.currentItemChanged.connect(self.refresh_review)
        self.catalog('', {}, False)
        self.configure()

    def ask(self):
        if self.job.busy:
            return
        text = self.text.text().strip()
        if not text:
            self.chat_state.setText('유아에게 보낼 말을 입력해 주세요.')
            return
        self.inspect(text)
        config = self.studio.save()
        connect = self.studio.service_client('preview', 'ua', snapshot=config)
        if monotonic() - self.last > 900:
            self.history.clear()
        history = list(self.history)
        self.send.setEnabled(False)
        self.text.clear()
        provider = config['providers'].get(config['ua_model'].get('provider'))
        remote = provider and not endpoint(provider)[1]
        self.chat_state.setText('허용한 외부 모델로 질문과 최근 문답을 보내고 있어요…' if remote else '유아가 답을 준비하고 있어요…')

        def done(state, value):
            self.send.setEnabled(True)
            if state != 'done' or not isinstance(value, str) or not value.strip():
                self.chat_state.setText(str(value) if state == 'failed' else '이번 대화를 마쳤어요. 다시 질문할 수 있어요.')
                return
            self.history.append({'user': text, 'assistant': value.strip()[:500]})
            self.last = monotonic()
            self.chat.setPlainText('\n\n'.join(f"나  {p['user']}\n유아  {p['assistant']}" for p in self.history))
            self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())
            self.chat_state.setText('답을 받았어요. 최근 문답 3쌍은 파일에 저장하지 않아요.')
            if self.detect.isChecked() and detect(value.strip(), spoken=True):
                self.inspect(value.strip(), spoken=True)

        self.job.start(lambda cancel, _: connect(cancel).request('answer', prompt=text, history=history, cancel=cancel), done)

    def reset_chat(self):
        self.job.stop()
        self.history.clear()
        self.last = 0.
        self.chat.clear()
        self.chat_state.setText('로컬 대화를 초기화했어요.')

    def test_text(self):
        if not self.text.text().strip():
            self.note.setText('시험할 행동 문장을 입력해 주세요.')
        else:
            self.inspect(self.text.text())

    def inspect(self, text, *, spoken=False):
        if not self.detect.isChecked():
            self.note.setText('행동 감지가 꺼져 있어요.')
            return
        kind = detect(text, spoken=spoken)
        if not self.studio.send_action({'op': 'spoken_action' if spoken else 'action', 'text': text}):
            suffix = NOTES['offline'] if self.execute.isChecked() else NOTES['detected']
            self.note.setText(f'{LABELS[kind]} · {suffix}' if kind else NOTES['unknown'])

    def configure(self):
        detecting = self.detect.isChecked()
        can_execute = detecting and bool(self.latest_catalog[0])
        self.execute.setEnabled(can_execute)
        if not can_execute:
            self.execute.setChecked(False)
        if not self.execute.isChecked():
            self.queue.clear()
        self.refresh_review()
        can_auto = can_execute and self.execute.isChecked() and self.studio.broadcast_connected
        if not can_auto:
            self.auto_kind = None
        self.auto_choice.setEnabled(can_auto and self.auto_kind is None)
        self.auto_button.setEnabled(can_auto)
        self.auto_button.setText('자동 동작 중지' if self.auto_kind else '선택한 동작 자동 허용')
        can_reload = bool(self.studio.action_lane())
        self.reload_keys.setEnabled(can_reload)
        self.motion.setEnabled(not self.studio.broadcast_lane.process)
        self.motion.setText('시험 연결 닫기' if self.studio.motion_lane.process else 'VTube Studio 시험 연결')
        self.studio.send_action({'op': 'configure', 'detect': detecting, 'execute': self.execute.isChecked(),
                                 'auto': [self.auto_kind] if self.auto_kind else [], 'bindings': self.studio.config['action_bindings']})

    def toggle_auto(self):
        if self.auto_kind:
            self.auto_kind = None
        elif self.studio.broadcast_connected and self.latest_catalog[0] and self.execute.isChecked():
            kind = self.auto_choice.currentData()
            if QMessageBox.question(self.studio, '이번 방송의 동작 자동 허용',
                                    f'이번 방송에 새로 들어온 시청자의 ‘{LABELS[kind]}’ 요청만 자동으로 실행할까요?',
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            if not (self.studio.broadcast_connected and self.latest_catalog[0] and self.execute.isChecked()):
                return
            self.auto_kind = kind
        self.configure()

    def connection_closed(self):
        self.execute.setChecked(False)
        self.auto_kind = None
        self.queue.clear()
        self.note.setText('연결을 닫고 대기 요청을 비웠어요.')
        self.motion_status.setText('VTube Studio를 연결하지 않았어요.')
        self.catalog('', {}, False)
        self.configure()

    def motion_event(self, data):
        if data['event'] == 'motion':
            code = data.get('code')
            if code in MESSAGES:
                self.motion_status.setText(MESSAGES[code])
                if code in ('vts_offline', 'vts_auth', 'vts_disconnected', 'vts_timeout', 'vts_no_model'):
                    self.execute.setChecked(False)
        elif data['event'] == 'catalog':
            self.catalog(data['model'], data['keys'], data['head'])
        elif data['event'] == 'actions':
            self.show_requests(data)

    def show_requests(self, data):
        current = self.queue.currentItem()
        selected = current.data(ROLE)['id'] if current else None
        self.queue.clear()
        for row in data['pending'] if self.execute.isChecked() else ():
            item = QListWidgetItem(f"{LABELS[row['kind']]} · {SOURCE[row['source']]} · " +
                                   ('승인됨' if row['approved'] else '승인 대기') +
                                   (f" · 요청 {row['combined']}건" if row['combined'] > 1 else ''))
            item.setData(ROLE, row)
            self.queue.addItem(item)
            if row['id'] == selected:
                self.queue.setCurrentItem(item)
        if self.queue.currentItem() is None and self.queue.count():
            self.queue.setCurrentRow(0)
        reply = NOTES.get(data.get('code'), '')
        title = LABELS.get(data.get('kind'), '')
        if title and data.get('source') in SOURCE:
            title = f"{SOURCE[data['source']]} · {title}"
        if data.get('active'):
            title = '실행 중: ' + LABELS[data['active']['kind']]
        self.note.setText(f'{title + " · " if title else ""}{reply} (감지 {data["seen"]}건)')
        self.refresh_review()

    def refresh_review(self, *_):
        has_pending = self.queue.count() > 0
        self.queue.setVisible(has_pending)
        self.queue_empty.setVisible(not has_pending)
        row = self.queue.currentItem()
        self.approve.setEnabled(bool(row and not row.data(ROLE)['approved']))
        self.skip.setEnabled(row is not None)

    def decide(self, value):
        if item := self.queue.currentItem():
            self.studio.send_action({'op': 'decide_action', 'id': item.data(ROLE)['id'], 'approve': value})

    def catalog(self, model, keys, head):
        previous = self.latest_catalog
        self.latest_catalog = model, keys, head
        if previous[0] and previous[0] != model:
            self.execute.setChecked(False)
            self.auto_kind = None
            self.queue.clear()
        if previous != self.latest_catalog or not self.effects['spin'].count():
            self.load_bindings()
        if model:
            self.motion_status.setText('현재 모델 연결 · ' + ('고개 입력 있음' if head else '고개 입력 없음') +
                                       f' · 선택 가능한 단축 동작 {len(keys)}개')
        if previous[0] != model:
            self.configure()

    def copy_notice(self):
        QApplication.clipboard().setText('움직임을 부탁해 줘서 고마워요! 같은 요청은 모아서 확인할게요. '
                                         '조금 기다렸다면 잠깐 뒤에 다시 부탁해 주세요.')

    def load_bindings(self):
        self.model, keys, _ = self.latest_catalog
        for kind, widget in self.effects.items():
            widget.clear()
            widget.addItem('연결 안 함', '')
            for id_, name in keys.items():
                widget.addItem(name, id_)
            binding = self.studio.config['action_bindings'].get(kind, {})
            widget.setCurrentIndex(max(0, widget.findData(binding.get('key', ''))) if binding.get('model') == self.model else 0)
            widget.setEnabled(bool(self.model))
        self.save_keys.setEnabled(bool(self.model))

    def save_bindings(self):
        if not self.model:
            return
        bindings = {kind: {'model': self.model, 'key': widget.currentData()} for kind, widget in self.effects.items() if widget.currentData()}
        self.studio.update_action_bindings(bindings)
        self.configure()
        self.motion_status.setText('동작 연결을 이 컴퓨터에 저장했어요.')
