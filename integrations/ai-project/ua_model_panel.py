"""Model registration, endpoint tests, and reusable model selection for any track."""
import json
from urllib.parse import urlsplit

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QMessageBox, QVBoxLayout, QWidget

from ua_config import check_model, check_provider, endpoint
from ua_panel import Job, button, form_layout, label
from ua_setup import OFFICIAL, PRESETS


KINDS = {'ollama': 'Ollama', 'openai-compatible': 'OpenAI 호환 (같은 PC)', 'openai': 'OpenAI API', 'gemini': 'Gemini API'}
BASE_URLS = {'ollama': 'http://127.0.0.1:11434', 'openai-compatible': 'http://127.0.0.1:1234/v1', **OFFICIAL}
TEST_QUESTION = '안녕하세요. 연결 시험에 성공했다는 뜻으로 짧게 인사해 주세요.'


def catalog_key(name, entry):
    return name, json.dumps({k: v for k, v in entry.items() if k != 'label'}, sort_keys=True)


def connection_label(name, entry):
    return f'{entry.get("label") or name} ({KINDS[entry["type"]]})'


def error_text(error, entry):
    if getattr(error, 'code', '') == 'PROVIDER_CONNECT' and entry:
        target = KINDS[entry['type']]
        return f'{target}에 연결하지 못했어요. 실행 상태와 주소를 확인해 주세요.'
    return str(error)


def device_text(result):
    text = f'요청 {result["requested"].upper()} / 실제 {result["device"].upper()}'
    if result['device'] == 'cuda' and result.get('gpu_layers', 0) > 0:
        text += f' ({result["gpu_layers"]}개 층 사용)'
    return text + (' · CUDA 실패 후 허용된 CPU로 전환' if result.get('fallback') else '')


class ModelPicker(QWidget):
    changed = Signal()

    def __init__(self, parent=None, *, show_provider=True):
        super().__init__(parent)
        self.providers, self.catalogs = {}, {}
        self.model_memory = {}
        self.updating = False
        self.previous = None
        form = form_layout()
        form.setContentsMargins(0, 0, 0, 0)
        self.setLayout(form)
        self.provider = QComboBox()
        self.provider.setAccessibleName('사용할 모델 연결')
        form.addRow('모델 연결', self.provider)
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.lineEdit().setMaxLength(160)
        self.model.lineEdit().setPlaceholderText('목록에서 고르거나 정확한 이름 입력')
        self.model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.model.setAccessibleName('제공자의 모델 이름')
        form.addRow('모델 이름', self.model)
        self.preset = QComboBox()
        for name, preset in PRESETS.items():
            self.preset.addItem(preset['label'], name)
        self.preset.setAccessibleName('내장 Qwen 모델')
        form.addRow('내장 모델', self.preset)
        self.device = QComboBox()
        for value in ('cpu', 'cuda'):
            self.device.addItem(value.upper(), value)
        self.device.setAccessibleName('내장 모델 실행 장치')
        form.addRow('실행 장치', self.device)
        self.fallback = QCheckBox('CUDA 실행에 실패하면 CPU 사용')
        form.addRow(self.fallback)
        self.hint = label('', 'note')
        form.addRow(self.hint)
        form.setRowVisible(self.provider, show_provider)
        self.provider.currentIndexChanged.connect(self.switch)
        self.model.editTextChanged.connect(self.update_controls)
        self.preset.currentIndexChanged.connect(self.update_controls)
        self.device.currentIndexChanged.connect(self.update_controls)
        self.fallback.toggled.connect(self.update_controls)
        self.configure({}, {}, {'provider': 'builtin', 'id': 'quality'})

    def configure(self, providers, catalogs, choice=None):
        choice = self.choice() if choice is None else choice
        name = choice.get('provider', 'builtin')
        self.providers, self.catalogs = providers, catalogs
        self.updating = True
        self.provider.clear()
        self.provider.addItem('내장 Qwen', 'builtin')
        for id_, entry in providers.items():
            self.provider.addItem(connection_label(id_, entry), id_)
        if self.provider.findData(name) < 0:
            self.provider.addItem(f'등록되지 않은 연결: {name}', name)
        self.provider.setCurrentIndex(self.provider.findData(name))
        if name == 'builtin':
            self.preset.setCurrentIndex(self.preset.findData(choice.get('id', 'quality')))
            self.device.setCurrentIndex(self.device.findData(choice.get('device', 'cpu')))
            self.fallback.setChecked(choice.get('cpu_fallback', False))
        self.fill_models(name, choice.get('id', ''))
        self.previous = name
        self.updating = False
        self.update_controls(notify=False)

    def fill_models(self, name, keep):
        self.model.clear()
        if entry := self.providers.get(name):
            self.model.addItems(self.catalogs.get(catalog_key(name, entry)) or [])
        self.model.setEditText(keep)

    def switch(self, *_):
        if self.updating:
            return
        name = self.provider.currentData()
        if self.previous != 'builtin':
            self.model_memory[self.previous] = self.model.currentText().strip()
        self.updating = True
        self.fill_models(name, self.model_memory.get(name, ''))
        self.updating = False
        self.previous = name
        self.update_controls()

    def update_controls(self, *_, notify=True):
        if self.updating:
            return
        form = self.layout()
        name = self.provider.currentData()
        builtin = name == 'builtin'
        for widget in (self.preset, self.device):
            form.setRowVisible(widget, builtin)
        form.setRowVisible(self.fallback, builtin and self.device.currentData() == 'cuda')
        form.setRowVisible(self.model, not builtin)
        if builtin:
            hint = ''
        elif not (entry := self.providers.get(name)):
            hint = '이 연결을 등록하거나 다른 모델을 골라 주세요.'
        else:
            url, local = endpoint(entry)
            ids = self.catalogs.get(catalog_key(name, entry))
            hint = '목록을 확인하지 않았어요. 모델 이름을 직접 입력해도 돼요.' if ids is None else (
                '목록에 없는 이름이에요. 정확한 이름을 확인해 주세요.' if self.model.currentText() not in ids else '')
            if not local:
                notice = f'외부 전송: {urlsplit(url).netloc}' if entry.get('allow_remote') else '외부 전송 꺼짐 · 모델 연결에서 허용해야 쓸 수 있어요.'
                hint = f'{notice}\n{hint}'.strip()
        self.hint.setText(hint)
        form.setRowVisible(self.hint, bool(hint))
        if notify:
            self.changed.emit()

    def choice(self):
        name = self.provider.currentData() or 'builtin'
        if name == 'builtin':
            device = self.device.currentData()
            return {'provider': name, 'id': self.preset.currentData(), 'device': device,
                    'cpu_fallback': device == 'cuda' and self.fallback.isChecked()}
        return {'provider': name, 'id': self.model.currentText().strip()}


class ModelPanel:
    def __init__(self, studio, layout, form, footer):
        self.studio = studio
        self.job = Job(studio)
        self.catalogs = {}
        self.id = 'builtin'
        self.picker = QComboBox()
        self.picker.setAccessibleName('편집할 모델 연결')
        form.addRow('편집할 연결', self.picker)
        self.conflict = QWidget()
        decisions = QVBoxLayout(self.conflict)
        decisions.setContentsMargins(0, 0, 0, 0)
        self.file_status = label('', 'status')
        decisions.addWidget(self.file_status)
        pair = QHBoxLayout()
        decisions.addLayout(pair)
        self.use_file = button(pair, '파일 설정 적용', studio.accept_file_settings)
        self.keep_screen = button(pair, '화면 수정 유지', studio.keep_screen_settings)
        layout.insertWidget(1, self.conflict)
        self.edit_button = button(layout, '연결 설정 편집', self.toggle_editor)
        self.edit_button.setCheckable(True)

        self.editor = QWidget()
        editor = form_layout()
        self.editor.setLayout(editor)
        self.alias = QLineEdit()
        self.alias.setMaxLength(32)
        self.alias.setAccessibleName('연결 ID (영문 소문자)')
        self.alias.setPlaceholderText('예: studio-ollama')
        self.name = QLineEdit()
        self.name.setMaxLength(48)
        self.name.setAccessibleName('연결 이름')
        self.name.setPlaceholderText('예: 내 PC의 Ollama')
        self.kind = QComboBox()
        self.kind.setAccessibleName('제공자 종류')
        for key, title in KINDS.items():
            self.kind.addItem(title, key)
        self.url = QLineEdit()
        self.url.setMaxLength(300)
        self.url.setAccessibleName('모델 연결 주소')
        self.remote = QCheckBox('이 연결에 질문·가상 상황·캐릭터 지침 보내기 허용')
        self.skip = QCheckBox('모델 목록 없이 이름 직접 입력')
        self.key = QLineEdit()
        self.key.setMaxLength(4096)
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setAccessibleName('모델 키')
        self.key.setPlaceholderText('입력하면 이번 실행에서만 사용')
        for title, field in [('연결 ID', self.alias), ('연결 이름', self.name), ('제공자', self.kind), ('기본 주소', self.url),
                             ('모델 키', self.key), ('', self.remote), ('', self.skip)]:
            if title:
                editor.addRow(title, field)
            else:
                editor.addRow(field)
        self.key_status = label('', 'note')
        editor.addRow(self.key_status)
        key_actions = QHBoxLayout()
        editor.addRow(key_actions)
        self.vault_keep = button(key_actions, 'OS 보관함에 키 저장', lambda: self.action(self.keep_key))
        self.vault_forget = button(key_actions, '보관한 키 지우기', lambda: self.action(self.forget_key))
        layout.addWidget(self.editor)

        self.test_model = ModelPicker(show_provider=False)
        layout.addWidget(self.test_model)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.probe = button(actions, '연결 확인 · 목록 갱신', lambda: self.action(self.catalog, error_target=self.connection_result))
        self.try_answer = button(actions, '고정 질문으로 답변 시험', lambda: self.action(self.answer, error_target=self.answer_result))
        self.connection_result = label('연결 확인: 아직 시험하지 않았어요.', 'readout')
        self.answer_result = label('답변 시험: 아직 시험하지 않았어요.', 'readout')
        layout.addWidget(self.connection_result)
        layout.addWidget(self.answer_result)
        layout.addWidget(label('목록 확인은 질문을 보내지 않아요. 답변 시험은 안내된 연결에 고정 질문만 보내요.', 'note'))
        layout.addStretch()

        self.save_button = button(footer, '연결 설정 저장', lambda: self.action(self.save), primary=True)
        self.stop_button = button(footer, '시험 중지', self.job.stop)
        self.stop_button.hide()
        self.kind.currentIndexChanged.connect(self.new_type)
        self.picker.currentIndexChanged.connect(self.change_connection)
        self.url.textEdited.connect(self.endpoint_edited)
        self.alias.textEdited.connect(self.endpoint_edited)
        self.remote.toggled.connect(self.permission_edited)
        self.refresh()

    @property
    def providers(self):
        return self.studio.config['providers']

    def action(self, operation, *, error_target=None):
        try:
            operation()
        except (RuntimeError, ValueError, OSError) as error:
            message = str(error) if isinstance(error, RuntimeError) else '설정을 저장하지 못했어요. 파일과 접근 권한을 확인해 주세요.'
            self.studio.status.setText(message)
            if error_target is not None:
                prefix = '연결 확인' if error_target is self.connection_result else '답변 시험'
                error_target.setText(f'{prefix}: {message}')
        finally:
            self.update_file_status()

    def update_file_status(self):
        state = self.studio.settings
        pending = state.pending is not None
        self.conflict.setVisible(bool(state.issue or pending or state.keep_draft))
        self.file_status.setText(state.issue + ' 마지막 정상 설정을 쓰고 있어요.' if state.issue else
                                '설정 파일과 화면이 모두 바뀌었어요. 적용할 쪽을 골라 주세요.' if pending else
                                '화면 수정을 유지했어요. 설정 저장을 눌러야 파일에 반영돼요.')
        self.use_file.setVisible(pending)
        self.keep_screen.setVisible(pending)
        self.save_button.setEnabled(not (self.job.busy or state.issue or pending) and self.id != 'builtin')
        self.save_button.setVisible(self.id != 'builtin' and (self.id == 'new:' or self.edit_button.isChecked()))

    def refresh(self, show=None):
        active = show or self.id
        self.picker.blockSignals(True)
        self.picker.clear()
        self.picker.addItem('내장 Qwen', 'builtin')
        for name, entry in self.providers.items():
            self.picker.addItem(connection_label(name, entry), name)
        self.picker.addItem('새 연결 등록…', 'new:')
        self.picker.setCurrentIndex(max(0, self.picker.findData(active)))
        self.picker.blockSignals(False)
        self.load()

    def change_connection(self, *_):
        if self.dirty() or self.key.text():
            answer = QMessageBox.question(self.studio, '편집 중인 연결', '저장하지 않은 연결 수정을 버리고 다른 연결을 열까요?',
                                          QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                                          QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Discard:
                self.picker.blockSignals(True)
                self.picker.setCurrentIndex(self.picker.findData(self.id))
                self.picker.blockSignals(False)
                return
        self.load()

    def load(self, *_):
        self.id = self.picker.currentData()
        builtin, new = self.id == 'builtin', self.id == 'new:'
        self.edit_button.setVisible(not builtin and not new)
        self.edit_button.setChecked(new)
        self.toggle_editor()
        self.key.clear()
        stored = self.providers.get(self.id, {})
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(max(0, self.kind.findData(stored.get('type'))))
        self.kind.blockSignals(False)
        self.kind.setEnabled(new)
        self.alias.setReadOnly(not new)
        self.alias.setText(self.available_id('ollama') if new else self.id)
        self.name.setText(stored.get('label', ''))
        self.url.setText(stored.get('url', BASE_URLS['ollama']))
        self.remote.blockSignals(True)
        self.remote.setChecked(stored.get('allow_remote', False))
        self.remote.blockSignals(False)
        self.skip.setChecked(stored.get('skip_catalog', False))
        self.stored_fields = {k: stored[k] for k in ('key_env',) if k in stored}
        self.update_fields(stored)
        self.baseline = self.stamp()
        self.configure_test('' if not builtin else 'quality')
        self.connection_result.setText('연결 확인: 아직 시험하지 않았어요.')
        self.answer_result.setText('답변 시험: 아직 시험하지 않았어요.')
        self.update_file_status()

    def toggle_editor(self, *_):
        editing = self.id == 'new:' or (self.id != 'builtin' and self.edit_button.isChecked())
        self.editor.setVisible(editing)
        self.edit_button.setText('연결 설정 접기' if editing else '연결 설정 편집')
        self.update_file_status()

    def available_id(self, kind):
        return next((name for name in [kind, *(f'{kind}-{i}' for i in range(2, 26))] if name not in self.providers), kind)

    def new_type(self, *_):
        kind = self.kind.currentData()
        self.alias.setText(self.available_id(kind))
        self.url.setText(BASE_URLS[kind])
        self.remote.setChecked(False)
        self.skip.setChecked(False)
        self.key.clear()
        self.update_fields({})
        self.configure_test('')
        self.endpoint_edited()

    def endpoint_edited(self, *_):
        self.key.clear()
        self.connection_result.setText('연결 확인: 바꾼 연결의 목록을 다시 확인해 주세요.')
        self.answer_result.setText('답변 시험: 바꾼 연결에서 다시 시험해 주세요.')

    def permission_edited(self, *_):
        try:
            candidate = self.candidate()
        except RuntimeError:
            return
        self.configure_test(self.test_model.choice()['id'], candidate)

    def update_fields(self, stored):
        cloud = self.kind.currentData() in OFFICIAL
        remote_legacy = bool(stored) and not endpoint(stored)[1]
        self.remote.setVisible(cloud or remote_legacy)
        self.url.setReadOnly(cloud)
        self.skip.setVisible(not cloud)
        self.vault_keep.setEnabled(bool(stored))
        self.vault_forget.setEnabled(bool(stored))
        key = bool(stored) and self.studio.model_keys.get(self.id, stored) is not None
        self.key_status.setText('사용할 키가 있어요. 새로 입력하면 이번 실행의 키를 바꿔요.' if key else
                                '키가 필요한 연결만 입력하세요. 키는 설정·장면 파일에 넣지 않아요.')

    def stamp(self):
        return (self.alias.text(), self.name.text(), self.kind.currentData(), self.url.text(), self.remote.isChecked(), self.skip.isChecked())

    def dirty(self):
        return self.id != 'builtin' and self.stamp() != self.baseline

    def candidate(self):
        if self.id == 'builtin':
            return 'builtin', None
        name, kind, url = self.alias.text().strip(), self.kind.currentData(), self.url.text().strip().rstrip('/')
        if self.id == 'new:' and name in self.providers:
            raise RuntimeError('이미 쓰고 있는 연결 ID예요. 다른 ID를 입력해 주세요.')
        entry = {**self.stored_fields, 'type': kind, 'url': url}
        if self.name.text().strip():
            entry['label'] = self.name.text().strip()
        if self.remote.isChecked():
            entry['allow_remote'] = True
        if self.skip.isChecked() and kind not in OFFICIAL:
            entry['skip_catalog'] = True
        check_provider(name, entry)
        if kind not in OFFICIAL and not endpoint(entry)[1]:
            previous = self.providers.get(self.id)
            if not previous or endpoint(previous)[0] != url:
                raise RuntimeError('Ollama와 OpenAI 호환 새 연결에는 이 컴퓨터의 주소만 사용할 수 있어요.')
        return name, entry

    def configure_test(self, model, candidate=None):
        if candidate is None:
            candidate = ('builtin', None) if self.id == 'builtin' else (
                self.alias.text().strip(), self.providers.get(self.id) or {'type': self.kind.currentData(), 'url': BASE_URLS[self.kind.currentData()]})
        name, entry = candidate
        self.test_model.configure({name: entry} if entry else {}, self.catalogs, {'provider': name, 'id': model})
        self.probe.setText('내장 모델 열기 시험' if name == 'builtin' else '연결 확인 · 목록 갱신')

    def save(self):
        name, entry = self.candidate()
        typed = self.key.text().strip()
        if typed:
            self.studio.model_keys.checked(typed)
        self.studio.update_providers({**self.providers, name: entry})
        if typed:
            self.studio.model_keys.remember(name, entry, typed)
            self.studio.model_key_changed()
        self.refresh(name)
        self.studio.status.setText('장면에 연결을 쓸 수 있어요. 기존 에이전트·앱에 반영하려면 공통 처리를 다시 시작해 주세요.')

    def keep_key(self):
        if self.dirty() or self.id not in self.providers:
            raise RuntimeError('연결 설정을 먼저 저장해 주세요.')
        entry = self.providers[self.id]
        value = self.key.text().strip() or self.studio.model_keys.get(self.id, entry)
        if not value:
            raise RuntimeError('보관할 키를 입력해 주세요.')
        self.studio.model_keys.remember(self.id, entry, value, keep=True)
        self.studio.model_key_changed()
        self.key.clear()
        self.update_fields(entry)
        self.studio.status.setText('키를 이 컴퓨터의 비밀 보관함에 저장했어요.')

    def forget_key(self):
        if self.id not in self.providers or self.dirty():
            raise RuntimeError('연결 설정을 먼저 저장해 주세요.')
        entry = self.providers[self.id]
        self.studio.model_keys.forget(self.id, entry)
        self.studio.model_key_changed()
        self.key.clear()
        self.update_fields(entry)
        self.studio.status.setText('이번 실행의 키와 보관한 키를 지웠어요.')

    def catalog(self):
        self.test('ready' if self.id == 'builtin' else 'catalog')

    def answer(self):
        self.test('answer')

    def test(self, op):
        name, entry = self.candidate()
        choice = self.test_model.choice()
        choice['provider'] = name
        if op != 'catalog':
            check_model(choice, {name: entry} if entry else {})
        fields = self.studio.model_request(choice, entry, typed=self.key.text().strip())
        if op == 'answer':
            fields['prompt'] = TEST_QUESTION
        get_client = self.studio.scene_client()
        result = self.answer_result if op == 'answer' else self.connection_result
        prefix = '답변 시험' if op == 'answer' else '연결 확인'
        stamp = self.id, self.stamp()
        result.setText(f'{prefix}: 처리 차례를 기다려요.')
        for widget in (self.picker, self.edit_button, self.editor, self.test_model, self.probe, self.try_answer, self.save_button):
            widget.setEnabled(False)
        self.stop_button.show()

        def run(cancel, started):
            return get_client(cancel).request(op, cancel=cancel, started=started, **fields)

        def done(state, value):
            for widget in (self.picker, self.edit_button, self.editor, self.test_model, self.probe, self.try_answer):
                widget.setEnabled(True)
            self.stop_button.hide()
            self.update_file_status()
            if stamp != (self.id, self.stamp()):
                return  # An accepted file change replaced this form while the test ran.
            if state == 'stopped':
                text = '중지했어요.'
            elif state == 'failed':
                text = error_text(value, entry)
            elif op == 'catalog':
                ids = value['ids']
                self.catalogs[catalog_key(name, entry)] = ids
                self.configure_test(choice.get('id', ''), (name, entry))
                self.studio.refresh_model_choices()
                text = (f'연결했어요. 모델 {len(ids)}개를 받았어요. 실제 답변은 별도로 시험하세요.' if ids is not None else
                        '목록을 확인하지 않았어요. 모델 이름을 입력하고 답변을 시험해 주세요.')
            elif op == 'ready':
                text = '내장 모델을 열었어요. ' + device_text(value)
            else:
                text = (f'답을 받았어요. {value["text"]}' if value['generated'] else '모델 호출 없이 작업대의 안내를 표시했어요.')
                if 'device' in value:
                    text += '\n' + device_text(value)
            result.setText(f'{prefix}: {text}')

        self.job.start(run, done, progress=lambda: result.setText(f'{prefix}: 처리 중이에요.'))
