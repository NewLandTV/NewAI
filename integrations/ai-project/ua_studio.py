"""Standalone NewAI panel for current Ai-project versions without a plugin loader."""
from copy import deepcopy
import os
from pathlib import Path
import json
import re
import shutil
import signal
import socket
import subprocess
import sys
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea,
                               QTabWidget, QVBoxLayout, QWidget)

from install import install
from ua_broadcast import AUTO_MESSAGES
from ua_config import ConfigFile, ModelKeys, check_model, endpoint
from ua_model_panel import ModelPanel, ModelPicker
from ua_scene_panel import ScenePanel
from ua_setup import (CONFIG, HERE, LEGACY, ROOT, TICKET, SECRETS, available_node, available_python, credential, discord_invite,
                      prepare_steps, builtin_presets, runtime_env, runtime_python, service_env)
from workbench_client import Workbench, WorkbenchError
from workbench_tools import NODE_VERSION
from ua_vts import MESSAGES as VTS_MESSAGES


STYLE = '''
QWidget { color: #21243d; background: #f3f2fa; font-size: 14px;
          font-family: Pretendard, "Malgun Gothic", "Apple SD Gothic Neo", "Noto Sans CJK KR", sans-serif; }
QWidget#bench, QWidget#bench QLabel { background: #272846; color: #f9f7ff; }
QLabel#title { font-size: 29px; font-weight: bold; }
QWidget#bench QLabel#ribbon { color: #dcd4ff; font-weight: bold; }
QLabel#status { background: #e6e2f4; padding: 10px; border-left: 3px solid #5a419c; }
QTabBar::tab { padding: 9px 12px; background: #e6e2f4; border-bottom: 2px solid #c6bedb; }
QTabBar::tab:selected { background: #fff; border-bottom: 3px solid #6045aa; font-weight: bold; }
QTabWidget::pane, QScrollArea { border: 1px solid #d4cde4; }
QPushButton, QComboBox, QLineEdit { background: #fff; padding: 7px 10px; border: 1px solid #8d83a5; border-radius: 5px; }
QPushButton:hover { background: #eae5fa; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus { border: 2px solid #6045aa; }
QCheckBox:focus, QTabBar:focus { background: #e6e2f4; }
QPushButton:disabled { color: #625d72; background: #e4e0ec; }
QPushButton#primary { color: white; background: #4f398b; font-weight: bold; }
QPushButton#primary:focus { border: 2px solid #9a82df; }
QPushButton#primary:disabled { background: #655d7b; }
QPushButton:checked { background: #e6e2f4; border-color: #6045aa; }
QLabel#note { color: #514969; font-size: 13px; }
QLabel#sectionTitle { font-weight: bold; }
QLabel#readout { background: #fff; border-left: 2px solid #a69abb; padding: 7px 9px; }
QFrame#signalBoard, QFrame#signalBoard QLabel { background: #ede9f6; }
QFrame#signalBoard { border: 1px solid #d4cde4; border-radius: 5px; }
QLabel#track { font-weight: 600; }
QFrame#signalBoard QLabel#trackState { color: #514969; }
QFrame#signalBoard QLabel#trackState[phase="processing"] { color: #4f398b; font-weight: bold; }
QFrame#signalBoard QLabel#trackState[phase="done"] { color: #1e6656; font-weight: bold; }
QFrame#signalBoard QLabel#trackState[phase="failed"] { color: #8a2a40; font-weight: bold; }
QFrame#signalBoard QLabel#trackState[phase="stopped"] { color: #75481c; font-weight: bold; }
QFrame#signalBoard QLabel#trackTime { font-family: "Consolas", monospace; color: #514969; font-size: 12px; }
'''
IDLE_CHOICES = {'normal': {'label': '보통'}, 'soft': {'label': '잔잔하게'}, 'off': {'label': '끔 · 립싱크만'}}
AUTO_LINES = {f'[자동 출력] {text}': code for code, text in AUTO_MESSAGES.items()}
MOTION_LINES = {f'[움직임] {text}': code for code, text in VTS_MESSAGES.items()}
DISCORD_STATUS = json.loads((ROOT / 'discord-status.json').read_text(encoding='utf-8'))
VERSION = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))['version']


class StudioPanel(QWidget):
    def __init__(self, parent=None, *, settings=None, ticket=TICKET, audio_factory=None):
        super().__init__(parent)
        self.setWindowTitle(f'NewAI 작업대 · v{VERSION}')
        self.setStyleSheet(STYLE)
        self.settings = settings if settings is not None else ConfigFile(CONFIG, LEGACY)
        self.config = deepcopy(self.settings.current)
        self.ticket = ticket
        self.model_keys = ModelKeys()
        self.entries = {}
        self.buttons = []
        self.process = None
        self.sequence = None
        self.resume_key = None
        self.finished_steps = set()
        self.result = None
        self.relay = None
        self.stage = ''
        self.output = ''
        self.stopping_auto = False
        self.service = None
        self.service_config = None
        self.service_launch = None
        self.service_credential_version = None
        self.credential_version = 0
        self.agent_widgets = []
        self.unsaved = set()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(9)
        bench = QWidget()
        bench.setObjectName('bench')
        header = QVBoxLayout(bench)
        header.setContentsMargins(16, 12, 16, 12)
        header.addWidget(self.label(f'내 컴퓨터에서 실행 · v{VERSION}', 'ribbon'))
        header.addWidget(self.label('NewAI 에이전트 작업대', 'title'))
        self.service_status = self.label('공통 처리 꺼짐 · 에이전트와 연결을 준비하세요.')
        header.addWidget(self.service_status)
        layout.addWidget(bench)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.status = self.label('처음이라면 실행 준비에서 Python과 Node.js를 확인해 주세요.', 'status')
        self.status.setAccessibleName('설치 및 연결 상태')
        layout.addWidget(self.status)
        self.aux_status = self.label('')
        self.aux_status.hide()
        layout.addWidget(self.aux_status)
        self.last_timing = self.label('')
        self.last_timing.hide()
        layout.addWidget(self.last_timing)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setAccessibleName('단계 진행 중')
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.stop = self.button(layout, '이 단계 중지', self.stop_task, managed=False)
        self.stop.hide()
        self.runtime_tab()
        self.model_tab()
        self.discord_tab()
        self.output_tab()
        self.apps_tab()
        self.model_panel = ModelPanel(self, *self.tab('모델 연결', '제공자별 연결을 등록한 뒤 모델 목록과 실제 답변을 따로 시험해요.'))
        scene_tab = self.tab('SMD 장면', '가상 상황을 참고하는 비공개 장면이에요. 마이크·스피커는 직접 실행할 때만 사용해요.')
        self.scene = ScenePanel(self, *scene_tab, **({'audio_factory': audio_factory} if audio_factory else {}))
        self.refresh_agents()
        self.settings_notice = None
        self.refresh_settings_notice()
        self.file_timer = QTimer(self)
        self.file_timer.setInterval(600)
        self.file_timer.timeout.connect(self.sync_settings)
        self.file_timer.start()

    @staticmethod
    def label(text, style=''):
        widget = QLabel(text)
        widget.setObjectName(style)
        widget.setTextFormat(Qt.TextFormat.PlainText)
        widget.setWordWrap(True)
        return widget

    def tab(self, name, intro):
        outer = QWidget()
        frame = QVBoxLayout(outer)
        frame.setContentsMargins(1, 3, 1, 3)
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(18, 17, 18, 12)
        page_layout.addWidget(self.label(intro))
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        page_layout.addLayout(form)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        frame.addWidget(scroll, 1)
        self.tabs.addTab(outer, name)
        return page_layout, form, frame

    def button(self, layout, text, action, *, primary=False, managed=True):
        button = QPushButton(text)
        if primary:
            button.setObjectName('primary')
        button.clicked.connect(lambda: self.call(action))
        layout.addWidget(button)
        if managed:
            self.buttons.append(button)
        return button

    def call(self, action):
        try:
            action()
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
            self.status.setText(str(error) if isinstance(error, RuntimeError) else '작업을 마치지 못했어요. 설치 경로와 접근 권한을 확인해 주세요.')

    def row(self, form, key, name, *, secret=False, choices=None):
        value = self.config.get(key, '')
        if choices:
            widget = QComboBox()
            for id_, choice in choices.items():
                widget.addItem(choice['label'], id_)
            widget.setCurrentIndex(widget.findData(value))
        elif isinstance(value, bool):
            widget = QCheckBox(name)
            widget.setChecked(value)
            form.addRow(widget)
            self.entries[key] = widget
            return widget
        else:
            widget = QLineEdit(value)
            widget.setMaxLength(512)
            if secret:
                widget.setEchoMode(QLineEdit.EchoMode.Password)
                widget.setAccessibleDescription('입력한 값은 화면에 표시하지 않아요.')
        widget.setAccessibleName(name)
        form.addRow(name, widget)
        self.entries[key] = widget
        return widget

    def model_tab(self):
        layout, form, footer = self.tab('에이전트', '기본 유아는 그대로 쓸 수 있어요. 다른 이름과 말투를 쓰려면 에이전트를 추가하세요.')
        self.agent_picker = QComboBox()
        self.agent_picker.setAccessibleName('편집할 에이전트')
        form.addRow('편집할 에이전트', self.agent_picker)
        self.agent_picker.currentIndexChanged.connect(self.edit_agent)
        self.agent_model = ModelPicker()
        self.agent_form = form
        self.draft = {}
        fields = [('name', '이름', QLineEdit()), ('instructions', '말투와 역할', QLineEdit()),
                  ('voice', '이 에이전트의 음성 사용', QCheckBox())]
        for key, label, widget in fields:
            self.draft[key] = widget
            if isinstance(widget, QCheckBox):
                widget.setText(label)
                form.addRow(widget)
            else:
                form.addRow(label, widget)
            widget.setAccessibleName(label)
            self.agent_widgets.append(widget)
        self.draft['name'].setMaxLength(48)
        self.draft['instructions'].setMaxLength(500)
        self.draft['instructions'].setPlaceholderText('예: 차분한 해요체로 짧게 답해요')
        form.addRow(self.agent_model)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.button(actions, '새 에이전트', self.new_agent)
        self.button(actions, '에이전트 저장', self.save_agent)
        self.button(actions, '삭제', self.remove_agent)
        self.prompt = QLineEdit()
        self.prompt.setMaxLength(420)
        self.prompt.setAccessibleName('에이전트 시험 질문')
        self.prompt.setPlaceholderText('안녕하세요. 자신을 한 문장으로 소개해 주세요.')
        layout.addWidget(self.prompt)
        self.button(layout, '선택한 에이전트에 시험 질문', self.preview_agent)
        self.preview_result = self.label('시험 답변은 여기에 표시돼요.')
        self.preview_result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        layout.addWidget(self.preview_result)
        layout.addStretch()
        self.service_button = self.button(footer, '공통 처리 시작', self.toggle_service, primary=True)

    def runtime_tab(self):
        layout, form, footer = self.tab('실행 준비', 'Python 3.11 64비트와 Node.js 24가 필요해요. 위치를 비워 두면 기존 설치를 자동으로 찾아요.')
        for key, label in [('python', 'Python 3.11 위치'), ('node', 'Node.js 24 위치')]:
            field = QLineEdit(self.config[key])
            field.setMaxLength(512)
            field.setAccessibleName(label)
            self.entries[key] = field
            field.setPlaceholderText('자동으로 찾기')
            line = QHBoxLayout()
            line.addWidget(field, 1)
            choice = self.button(line, '파일 선택', lambda k=key: self.choose_tool(k))
            choice.setAccessibleName(label + ' 파일 선택')
            form.addRow(label, line)
        self.row(form, 'native', 'C++ 음성 처리 사용 (없으면 기존 방식)')
        self.row(form, 'debug', '개발 진단에 처리 시간 표시')
        self.button(layout, '감지된 실행 도구 확인', self.detect_tools)
        links = QHBoxLayout()
        layout.addLayout(links)
        self.button(links, '공식 Python 설치 안내', lambda: QDesktopServices.openUrl(QUrl('https://www.python.org/downloads/windows/')))
        if os.name == 'nt':
            self.button(links, 'Node.js 내려받기', self.download_node)
        else:
            self.button(links, '공식 Node.js 설치 안내', lambda: QDesktopServices.openUrl(QUrl('https://nodejs.org/en/download')))
        layout.addStretch()
        self.button(footer, '모델과 연결 도구 준비', self.prepare, primary=True)
        actions = QHBoxLayout()
        footer.addLayout(actions)
        self.button(actions, '개인 설정 저장', self.save_preferences)
        self.button(actions, '공통 처리 중지', self.stop_service)

    def output_tab(self):
        layout, form, footer = self.tab('방송 출력', '음성을 켜면 말하는 속도에 맞춰 자막이 나타나요. 음성을 끄면 승인된 답을 한 번에 표시해요.')
        self.agent_row(form, 'broadcast_agent')
        self.row(form, 'obs', 'OBS 자막 사용')
        self.row(form, 'obs_port', 'OBS 포트')
        self.row(form, 'obs_source', 'OBS 텍스트 소스 이름')
        self.row(form, 'secret_obs', 'OBS 비밀번호', secret=True)
        self.row(form, 'voice', '로컬 합성 음성 사용')
        self.row(form, 'vts', 'VTube Studio 움직임 사용')
        self.row(form, 'vts_port', 'VTube Studio 포트')
        self.row(form, 'vts_idle', '대기 움직임 강도', choices=IDLE_CHOICES)
        self.row(form, 'video', 'YouTube 영상 ID (리허설은 비워 두기)')
        self.button(layout, 'VTube Studio 권한과 입력 확인', lambda: self.check('vts'))
        motion_tests = QHBoxLayout()
        layout.addLayout(motion_tests)
        self.button(motion_tests, '입 열기 시험', lambda: self.check('vts-mouth'))
        self.button(motion_tests, '좌우 시선 시험', lambda: self.check('vts-gaze'))
        self.button(motion_tests, '고개 움직임 시험', lambda: self.check('vts-head'))
        self.button(layout, 'OBS 자막 연결 확인', lambda: self.check('obs'))
        self.button(layout, '시험 문구 소리 내어 재생', lambda: self.check('sound'))
        self.button(layout, 'OBS 비밀번호 보관', lambda: self.keep('obs'))
        self.button(layout, '보관한 OBS 비밀번호 지우기', lambda: self.forget('obs'))
        layout.addStretch()
        self.button(footer, '수동 승인으로 시작', self.launch_relay, primary=True)
        self.button(footer, '이번 연결에서 자동 출력', lambda: self.launch_relay(automatic=True))

    def discord_tab(self):
        layout, form, footer = self.tab('디스코드', '봇은 시작 명령을 보낸 사람의 말만 들어요. 녹음은 남기지 않고, 답변은 채널에 있는 사람이 함께 들어요.')
        self.agent_row(form, 'discord_agent')
        self.row(form, 'secret_discord', '디스코드 봇 토큰', secret=True)
        self.row(form, 'discord_voice', '음성 채널 대화 사용')
        layout.addWidget(self.label('실행 도구를 준비한 뒤 에이전트 탭에서 공통 처리를 시작하세요. 음성 채널에서는 봇을 멘션하고 ‘음성 시작’을 보내세요.'))
        self.button(layout, '로컬 텍스트 시험', lambda: self.check_discord('text'))
        self.button(layout, '로컬 음성 인식·합성 시험', lambda: self.check_discord('voice'))
        self.button(layout, '디스코드 개발자 포털 열기', lambda: QDesktopServices.openUrl(QUrl('https://discord.com/developers/applications')))
        self.button(layout, '봇 토큰 확인 후 서버 초대 열기', lambda: self.check('discord'))
        self.button(layout, '디스코드 봇 토큰 보관', lambda: self.keep('discord'))
        self.button(layout, '보관한 디스코드 봇 토큰 지우기', lambda: self.forget('discord'))
        layout.addStretch()
        self.button(footer, '디스코드 봇 시작', self.launch_discord, primary=True)

    def apps_tab(self):
        layout, form, _ = self.tab('Ai-project', 'Ai-project에 선택 모듈을 추가해요. 기존 명령과 방송 설정은 바꾸지 않아요.')
        self.agent_row(form, 'ai_agent')
        self.row(form, 'ai_project', 'Ai-project 폴더')
        self.button(layout, 'Ai-project 폴더 선택', self.choose)
        self.button(layout, 'Ai-project에 선택 모듈 추가', self.install_module)
        layout.addWidget(self.label('공통 처리를 시작한 뒤 Ai-project 콘솔에 /run newai_workbench를 입력하세요.'))
        layout.addStretch()

    def values(self):
        values = {}
        for key in self.config:
            if key == 'agents':
                values[key] = [a for a in self.config[key] if a['id'] not in self.unsaved]
                continue
            if key in ('providers', 'ua_model', 'preset'):
                values[key] = self.config[key]
                continue
            widget = self.entries[key]
            values[key] = (widget.isChecked() if isinstance(widget, QCheckBox) else widget.currentData()
                           if isinstance(widget, QComboBox) else widget.text().strip())
        return values

    def save(self):
        self.sync_settings()
        config = self.values()
        return self.settings.save(config)

    def refresh_settings_notice(self):
        issue, conflict = self.settings.issue, self.settings.pending is not None
        notice = (issue, conflict)
        if self.settings_notice != notice:
            if issue:
                self.status.setText('설정 파일 오류 · 마지막 정상 설정을 쓰고 있어요. 모델 연결 탭에서 자세히 확인하세요.')
            elif conflict:
                self.status.setText('파일과 화면이 모두 바뀌었어요. 모델 연결 탭에서 적용할 쪽을 골라 주세요.')
            elif self.settings_notice not in (None, ('', False)):
                self.status.setText('설정 파일 상태를 확인했어요. 진행 중인 요청에는 기존 선택을 사용해요.')
            self.settings_notice = notice
        self.model_panel.update_file_status()

    def agent_stamp(self):
        return self.draft['name'].text(), self.draft['instructions'].text(), self.draft['voice'].isChecked(), self.agent_model.choice()

    def has_draft(self):
        return (self.model_panel.dirty() or bool(self.model_panel.key.text()) or bool(self.unsaved) or
                self.agent_stamp() != self.agent_baseline or
                self.values() != self.settings.current)

    def sync_settings(self):
        if self.settings.poll(dirty=self.has_draft()):
            self.apply_file_settings()
        self.refresh_settings_notice()

    def apply_file_settings(self):
        self.config = deepcopy(self.settings.current)
        self.unsaved.clear()
        self.model_panel.refresh()
        for key, widget in self.entries.items():
            if key not in self.config or key in ('discord_agent', 'ai_agent', 'broadcast_agent'):
                continue
            value = self.config[key]
            if isinstance(widget, QCheckBox):
                widget.setChecked(value)
            elif isinstance(widget, QComboBox):
                widget.setCurrentIndex(widget.findData(value))
            else:
                widget.setText(value)
        self.refresh_agents(apply_config=True)
        self.scene.refresh_models()
        self.status.setText('파일에서 바뀐 설정을 불러왔어요. 실행 중인 요청에는 이전 선택이 유지돼요.')

    def accept_file_settings(self):
        self.sync_settings()
        if self.settings.pending is not None:
            self.settings.accept_file()
            self.apply_file_settings()
        self.refresh_settings_notice()

    def keep_screen_settings(self):
        self.sync_settings()
        self.settings.keep_screen()
        self.refresh_settings_notice()

    def update_providers(self, providers):
        # The editor has already captured its draft; save() must compare it with the file before reloading either side.
        config = self.settings.save({**self.settings.current, 'providers': providers})
        self.config['providers'] = config['providers']
        self.refresh_model_choices()

    def model_key_changed(self):
        self.credential_version += 1

    def refresh_model_choices(self):
        self.agent_model.configure(self.config['providers'], self.model_panel.catalogs)
        self.scene.refresh_models()

    def save_preferences(self):
        self.save()
        self.status.setText('개인 설정을 이 컴퓨터에 저장했어요. 공통 처리를 켜 둔 상태라면 다시 시작해 반영하세요.')

    def agent_row(self, form, key):
        self.entries[key] = QComboBox()
        self.entries[key].setAccessibleName('이 연결에 사용할 에이전트')
        form.addRow('사용할 에이전트', self.entries[key])

    def refresh_agents(self, show=None, *, apply_config=False):
        for key in ('discord_agent', 'ai_agent', 'broadcast_agent', 'editor'):
            picker = self.agent_picker if key == 'editor' else self.entries[key]
            selected = (show or picker.currentData()) if key == 'editor' else (
                self.config[key] if apply_config else picker.currentData() or self.config[key])
            picker.blockSignals(True)
            picker.clear()
            for id_, name in [('ua', '유아(U.A.)'), *((a['id'], a['name']) for a in self.config['agents']
                                                      if key == 'editor' or a['id'] not in self.unsaved)]:
                picker.addItem(name, id_)
            picker.setCurrentIndex(max(0, picker.findData(selected)))
            picker.blockSignals(False)
        self.edit_agent()

    def edit_agent(self, *_):
        id_ = self.agent_picker.currentData()
        agent = next((a for a in self.config['agents'] if a['id'] == id_), None)
        for field in self.draft.values():
            self.agent_form.setRowVisible(field, agent is not None)
            field.setEnabled(agent is not None)
        self.draft['name'].setText(agent['name'] if agent else '유아(U.A.)')
        self.draft['instructions'].setText(agent['instructions'] if agent else '')
        self.draft['voice'].setChecked(agent['voice'] if agent else True)
        model = agent.get('model', {}) if agent else self.config['ua_model']
        preset = agent['preset'] if agent else self.config['preset']
        selected = {**({'id': preset} if model.get('provider', 'builtin') == 'builtin' else {}), **model}
        self.agent_model.configure(self.config['providers'], self.model_panel.catalogs, selected)
        self.agent_baseline = self.agent_stamp()

    def new_agent(self):
        if len(self.config['agents']) >= 24:
            raise RuntimeError('추가 에이전트는 24개까지 저장할 수 있어요.')
        id_ = uuid4().hex
        self.unsaved.add(id_)
        self.config['agents'].append(dict(id=id_, name='새 에이전트', preset='fast', instructions='', voice=False))
        self.refresh_agents(id_)
        self.draft['name'].selectAll()
        self.draft['name'].setFocus()
        self.status.setText('이름과 역할을 입력한 뒤 에이전트 저장을 누르세요.')

    def save_agent(self):
        self.sync_settings()
        if self.settings.issue or self.settings.pending is not None:
            raise RuntimeError('모델 연결 탭에서 파일 오류를 고치거나 적용할 설정을 먼저 골라 주세요.')
        id_ = self.agent_picker.currentData()
        model = check_model(self.agent_model.choice(), self.config['providers'])
        if id_ != 'ua':
            name = self.draft['name'].text().strip()
            if not name:
                raise RuntimeError('에이전트 이름을 입력해 주세요.')
            agent = next(a for a in self.config['agents'] if a['id'] == id_)
            agent.update(name=name, model=model, instructions=self.draft['instructions'].text().strip(),
                         voice=self.draft['voice'].isChecked())
            if model['provider'] == 'builtin':
                agent['preset'] = model['id']
            self.unsaved.discard(id_)
        else:
            self.config['ua_model'] = model
            if model['provider'] == 'builtin':
                self.config['preset'] = model['id']
        self.refresh_agents(id_)
        self.save_preferences()

    def remove_agent(self):
        self.sync_settings()
        if self.settings.issue or self.settings.pending is not None:
            raise RuntimeError('모델 연결 탭에서 파일 오류를 고치거나 적용할 설정을 먼저 골라 주세요.')
        id_ = self.agent_picker.currentData()
        if id_ == 'ua':
            raise RuntimeError('기본 유아 에이전트는 지울 수 없어요.')
        if QMessageBox.question(self, '에이전트 삭제', '이 에이전트를 지우고 연결을 유아로 되돌릴까요?',
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.config['agents'] = [a for a in self.config['agents'] if a['id'] != id_]
        self.unsaved.discard(id_)
        self.refresh_agents('ua')
        self.save_preferences()

    def secret(self, kind):
        value = self.entries[f'secret_{kind}'].text().strip()
        if value:
            return value
        try:
            return credential(kind)
        except RuntimeError:
            return ''

    def keep(self, kind):
        widget = self.entries[f'secret_{kind}']
        if not (value := widget.text().strip()):
            raise RuntimeError('먼저 비밀값을 입력해 주세요.')
        credential(kind, value=value)
        widget.clear()
        self.status.setText('이 컴퓨터의 비밀 보관함에 저장했어요. 설정 파일에는 남기지 않았어요.')

    def forget(self, kind):
        if QMessageBox.question(self, '비밀 보관함', '보관한 비밀값을 이 컴퓨터에서 지울까요?',
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        credential(kind, remove=True)
        self.entries[f'secret_{kind}'].clear()
        self.status.setText('보관함에서 비밀값을 지웠어요.')

    def choose(self):
        if folder := QFileDialog.getExistingDirectory(self, 'Ai-project 폴더 선택'):
            self.entries['ai_project'].setText(folder)
            self.save()

    def install_module(self):
        if not (folder := self.save()['ai_project']):
            raise RuntimeError('먼저 Ai-project 폴더를 선택하세요.')
        try:
            install(Path(folder), ticket=self.ticket)
        except FileExistsError:
            raise RuntimeError('같은 이름의 다른 모듈이 이미 있어요. 기존 파일은 덮어쓰지 않았어요.') from None
        self.status.setText('NewAI 모듈을 추가했어요. 공통 처리를 시작하고 Ai-project에서 /run newai_workbench를 열어 주세요.')

    def choose_tool(self, key):
        title = 'Python 실행 파일 선택' if key == 'python' else 'Node.js 실행 파일 선택'
        if file := QFileDialog.getOpenFileName(self, title, filter='실행 파일 (*.exe)' if os.name == 'nt' else '모든 파일 (*)')[0]:
            self.entries[key].setText(file)
            self.detect_tools()

    def detect_tools(self):
        config = self.values()
        summary = []
        for name, key, find in [('Python 3.11', 'python', available_python), ('Node.js 24', 'node', available_node)]:
            try:
                summary.append(f'{name} 사용 가능: {find(config[key])}')
            except (RuntimeError, OSError, subprocess.SubprocessError):
                summary.append(f'{name}을 찾지 못했어요. 위치를 선택하거나 공식 배포본을 준비해 주세요.')
        self.status.setText('\n'.join(summary))

    def download_node(self):
        if QMessageBox.question(self, '공식 Node.js 받기', f'공식 Windows x64 Node.js {NODE_VERSION}을 이 사용자 폴더에 내려받을까요? 기존 설치와 시스템 경로는 바꾸지 않아요.',
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        def installed(code, _):
            if code == 0:
                self.entries['node'].clear()
                self.save()
                self.detect_tools()
            else:
                self.status.setText('Node.js를 준비하지 못했어요. 인터넷 또는 기존 사용자 폴더 설치를 확인하고 다시 시도해 주세요.')
        self.start('공식 Node.js를 받고 파일을 확인하는 중…', [sys.executable, str(HERE / 'workbench_tools.py')],
                   self.environ(self.values()), callback=installed)

    @staticmethod
    def service_settings(config):
        return json.dumps({key: config[key] for key in ('python', 'node', 'native', 'debug', 'agents', 'preset', 'discord_agent',
                                                      'ai_agent', 'broadcast_agent', 'providers', 'ua_model')}, sort_keys=True)

    def start_service(self, *, snapshot=None):
        if self.service is not None:
            self.status.setText('공통 처리가 이미 켜져 있어요. 설정을 바꿨다면 실행 준비에서 중지 후 다시 시작하세요.')
            return
        config = self.save() if snapshot is None else deepcopy(snapshot)
        node = available_node(config['node'])
        if self.ticket.exists():
            try:
                port = json.loads(self.ticket.read_text(encoding='utf-8'))['port']
                with socket.create_connection(('127.0.0.1', port), timeout=.3):
                    pass
            except (OSError, ValueError, KeyError, TypeError):
                self.ticket.unlink(missing_ok=True)
            else:
                raise RuntimeError('다른 작업대 창에서 공통 처리가 켜져 있어요. 그 창에서 먼저 중지해 주세요.')
        process = QProcess(self)
        self.service = process
        self.service_config = None
        event = Event()
        launch = {'event': event, 'key': None}
        self.service_launch = launch
        credential_version = self.credential_version
        qenv = QProcessEnvironment()
        for key, value in service_env(config).items():
            qenv.insert(key, value)
        process.setProcessEnvironment(qenv)
        process.setStandardErrorFile(QProcess.nullDevice())
        process.setWorkingDirectory(str(ROOT))
        output = bytearray()

        def read():
            output.extend(bytes(process.readAllStandardOutput()))
            while b'\n' in output:
                line, _, remaining = output.partition(b'\n')
                output[:] = remaining
                if self.service is not process:
                    continue
                if line.rstrip() == b'NEWAI_SERVICE_READY':
                    try:
                        key = json.loads(self.ticket.read_text(encoding='utf-8'))['key']
                        if not re.fullmatch('[a-f0-9]{64}', key):
                            raise ValueError()
                    except (OSError, ValueError, KeyError, TypeError):
                        process.kill()
                        continue
                    launch['key'] = key
                    event.set()
                    self.service_config = self.service_settings(config)
                    self.service_credential_version = credential_version
                    self.service_status.setText('공통 처리 켜짐 · 에이전트, 디스코드, Ai-project에서 사용할 수 있어요.')
                    self.service_button.setText('공통 처리 중지')
                elif match := re.fullmatch(rb'NEWAI_MODEL_MS (\d{1,7})\s*', line):
                    self.last_timing.setText(f'개발 진단 · 최근 생성 시간 {int(match[1]):,} ms')
                    self.last_timing.show()
                elif re.fullmatch(rb'NEWAI_MODEL_DEVICE cpu CUDA_(INIT|LOAD|MEMORY|RUNTIME)\s*', line):
                    self.status.setText('CUDA 실행에 실패해 허용된 CPU 경로로 전환했어요. 자세한 사유는 콘솔 점검에서 확인하세요.')

        def finished(*_):
            launch['key'] = None
            event.set()
            if self.service is process:
                self.service = self.service_config = self.service_credential_version = None
                self.service_status.setText('공통 처리 꺼짐 · 실행 도구를 준비한 뒤 다시 시작할 수 있어요.')
                self.service_button.setText('공통 처리 시작')
                process.deleteLater()

        process.readyReadStandardOutput.connect(read)
        process.finished.connect(finished)
        process.errorOccurred.connect(lambda error: finished() if error == QProcess.ProcessError.FailedToStart else None)
        self.service_status.setText('공통 처리 준비 중…')
        self.service_button.setText('시작 중지')
        credentials = {name: key for name, entry in config['providers'].items()
                       if (endpoint(entry)[1] or entry.get('allow_remote')) and (key := self.model_keys.get(name, entry))}
        payload = json.dumps({'config': config, 'credentials': credentials}, ensure_ascii=False).encode('utf-8') + b'\n'
        def initialize():
            nonlocal payload
            process.write(payload)
            payload = b''
        process.started.connect(initialize)
        process.start(node, [str(ROOT / 'model/workbench-service.mjs'), '--serve-stdin', str(self.ticket)])
        QTimer.singleShot(20_000, lambda: process.kill() if self.service is process and self.service_config is None else None)

    def toggle_service(self):
        if self.service:
            self.stop_service()
        else:
            self.start_service()

    def stop_service(self):
        if self.service:
            process = self.service
            process.closeWriteChannel()
            if not process.waitForFinished(1200) and self.service is process:
                process.kill()
                process.waitForFinished(1200)

    def shared_env(self, config, env):
        if self.service_config is None:
            raise RuntimeError('에이전트 탭에서 공통 처리를 시작해 주세요.')
        if self.service_config != self.service_settings(config) or self.service_credential_version != self.credential_version:
            raise RuntimeError('설정이 바뀌었어요. 실행 준비에서 공통 처리를 중지한 뒤 다시 시작해 주세요.')
        env['NEWAI_SERVICE_TICKET'] = str(self.ticket)
        return env

    def model_request(self, choice, entry, *, typed='', scene=''):
        fields = {'model': dict(choice), 'scene': scene}
        if entry is not None:
            _, local = endpoint(entry)
            if not local and not entry.get('allow_remote'):
                raise WorkbenchError('PROVIDER_REMOTE')
            key = self.model_keys.checked(typed) if typed else self.model_keys.get(choice['provider'], entry)
            if (entry['type'] in ('openai', 'gemini') or entry.get('key_env')) and not key:
                raise WorkbenchError('PROVIDER_KEY')
            fields.update(connection=deepcopy(entry), model_key=key)
        return fields

    def scene_client(self):
        if self.service is None:
            self.start_service(snapshot=self.settings.current)
        launch, ticket = self.service_launch, self.ticket

        def connect(cancel):
            while not launch['event'].wait(.05):
                if cancel.is_set():
                    raise InterruptedError()
            if cancel.is_set():
                raise InterruptedError()
            if not (key := launch['key']):
                raise RuntimeError('공통 처리를 열지 못했어요. 실행 준비에서 Node.js와 연결 도구를 확인해 주세요.')
            client = Workbench(ticket, 'smd')
            client.session_key = key
            return client
        return connect

    def preview_agent(self):
        if self.agent_picker.currentData() in self.unsaved:
            raise RuntimeError('에이전트를 먼저 저장해 주세요.')
        config = self.save()
        env = self.shared_env(config, self.environ(config))
        message = self.prompt.text().strip() or self.prompt.placeholderText()
        self.preview_result.setText('답을 만드는 중…')

        def result(code, output):
            self.preview_result.setText(output or '답을 받지 못했어요. 모델과 연결을 확인해 주세요.')
            self.status.setText('시험 답변을 받았어요.' if code == 0 else '시험 답변을 받지 못했어요.')

        self.start('선택한 에이전트가 답을 만드는 중…',
                   [self.checked_python(), str(HERE / 'ua_studio_task.py'), 'preview', self.agent_picker.currentData()], env,
                   callback=result, input_text=message)

    def environ(self, config, kind=''):
        env = runtime_env(config)
        if kind in SECRETS:
            env[SECRETS[kind]] = self.secret(kind)
        if kind == 'discord' and not env[SECRETS[kind]]:
            raise RuntimeError('디스코드 개발자 포털의 봇 토큰을 입력해 주세요.')
        return env

    def busy(self, value):
        for button in self.buttons:
            button.setEnabled(not value)
        for widget in self.entries.values():
            widget.setEnabled(not value)
        for widget in [self.agent_picker, self.agent_model, self.prompt, *self.agent_widgets]:
            widget.setEnabled(not value)
        if not value:
            # Restore field permissions without overwriting edits.
            is_ua = self.agent_picker.currentData() == 'ua'
            for widget in self.agent_widgets:
                widget.setEnabled(not is_ua)
        self.progress.setVisible(value)
        self.stop.setVisible(value)

    def prepare_scene(self, preset, voice):
        if self.process is not None:
            raise RuntimeError('실행 준비의 이전 작업을 먼저 마쳐 주세요.')
        if self.service is not None:
            raise RuntimeError('실행 준비에서 공통 처리를 중지한 뒤 모델·음성 도구를 준비해 주세요.')
        self.prepare(scene_presets=(preset,) if preset else (), scene_voice=voice)
        self.tabs.setCurrentIndex(0)

    def prepare(self, *, scene_presets=None, scene_voice=False):
        config = self.save() if scene_presets is None else self.settings.current
        if self.service is not None:
            raise RuntimeError('준비 전에 공통 처리를 먼저 중지해 주세요.')
        if self.relay and self.relay.poll() is None:
            raise RuntimeError('먼저 열려 있는 방송 리허설을 중지해 주세요.')
        key = (config['python'], config['node'], builtin_presets(config), config['voice'], config['discord_voice'], scene_presets, scene_voice)
        if key != self.resume_key or not runtime_python(selected=config['python']).is_file():
            self.finished_steps.clear()
        self.resume_key = key
        self.sequence = iter(prepare_steps(config, scene_presets=scene_presets, scene_voice=scene_voice))
        self.sequence_env = self.environ(config)
        self.next_step()

    def next_step(self):
        try:
            stage, command = next(step for step in self.sequence if step[0] not in self.finished_steps)
        except StopIteration:
            self.sequence = None
            self.finished_steps.clear()
            self.status.setText('준비했어요. 에이전트 탭에서 공통 처리를 시작한 뒤 질문을 시험해 보세요.')
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            self.sequence = None
            raise RuntimeError(str(error) if isinstance(error, RuntimeError) else '설치 도구를 열지 못했어요.') from None
        else:
            self.start(stage, command, self.sequence_env)

    def checked_python(self):
        python = runtime_python(selected=self.entries['python'].text().strip())
        if not python.is_file():
            raise RuntimeError('먼저 실행 준비에서 모델과 연결 도구를 준비해 주세요.')
        return str(python)

    def check(self, kind):
        config = self.save()
        env = self.environ(config, kind)
        if kind == 'sound' and self.service_config is not None:
            self.shared_env(config, env)
        if kind.startswith('vts'):
            if self.relay and self.relay.poll() is None:
                raise RuntimeError('열려 있는 수동 방송 창을 먼저 닫고 움직임을 시험해 주세요.')
            label = 'VTube Studio에서 플러그인 권한을 허용한 뒤 캐릭터를 봐 주세요.'
        else:
            label = '선택한 항목을 점검하는 중이에요.'

        def result(code, output):
            if kind == 'discord' and code == 0:
                QDesktopServices.openUrl(QUrl(discord_invite(output, config['discord_voice'])))
                self.status.setText('서버 초대 페이지를 열었어요. 대상 서버의 관리자가 허용해 주세요.')
            else:
                self.status.setText(output or '점검하지 못했어요. 선택한 모델과 연결 설정을 확인해 주세요.')

        self.start(label, [self.checked_python(), str(HERE / 'ua_studio_task.py'), kind], env, callback=result)

    def launch_discord(self):
        config = self.save()
        self.checked_python()
        env = self.shared_env(config, self.environ(config, 'discord'))
        self.apply_agent_voice(config, 'discord_agent', env, 'NEWAI_VOICE')
        env['NEWAI_STUDIO'] = '1'
        self.start('디스코드 봇 시작 중…', [available_node(config['node']), str(ROOT / 'index.js')], env, live='discord')
        self.stop.setText('디스코드 봇 중지')

    def check_discord(self, kind):
        config = self.save()
        self.checked_python()
        env = self.environ(config)
        if kind == 'text' or self.service_config is not None:
            self.shared_env(config, env)
        env['NEWAI_STUDIO'] = '1'
        self.start('디스코드용 로컬 도구 시험 중…', [available_node(config['node']), str(ROOT / 'index.js'), f'--check-{kind}'],
                   env, live='discord-check')

    def launch_relay(self, *, automatic=False):
        if self.relay and self.relay.poll() is None:
            raise RuntimeError('리허설 창이 이미 열려 있어요. 그 창에서 Ctrl+C를 누르면 중지할 수 있어요.')
        config = self.save()
        flags = [f'--{key}' for key in ('obs', 'voice', 'vts') if config[key]]
        voice_env = {}
        self.apply_agent_voice(config, 'broadcast_agent', voice_env, 'NEWAI_VOICE')
        if voice_env.get('NEWAI_VOICE') == '0' and '--voice' in flags:
            raise RuntimeError('방송에 선택한 에이전트의 음성을 켜거나 방송 음성 사용을 꺼 주세요.')
        video = self.entries['video'].text().strip()
        if video:
            if not re.fullmatch(r'[A-Za-z0-9_-]{11}', video):
                raise RuntimeError('YouTube 주소 대신 영상 ID 11글자를 넣어 주세요.')
            flags.extend(['--video-id', video])
        args = [self.checked_python(), str(HERE / 'ua_broadcast.py'), *flags]
        env = self.environ(config, 'obs' if config['obs'] else '')
        if automatic:
            if not video or not (config['obs'] or config['voice']):
                raise RuntimeError('자동 출력은 YouTube 영상 ID와 OBS 자막 또는 음성을 켠 뒤 사용할 수 있어요.')
            if QMessageBox.question(self, '이번 연결에서 자동 출력',
                                    '새 !ua 질문에 대한 답을 한 건씩 승인하지 않고 내보내요. '
                                    '욕설 검사가 모든 표현을 막는 것은 아니에요. 이번 연결에서만 시작할까요?',
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            self.stopping_auto = False
            self.shared_env(config, env)
            self.start('자동 출력 준비 중 · 아직 내보내지 않아요.', [*args, '--auto'], env, live='auto')
            self.stop.setText('자동 출력 중지')
            return
        self.shared_env(config, env)
        options = {'creationflags': subprocess.CREATE_NEW_CONSOLE} if os.name == 'nt' else {}
        if os.name != 'nt':
            if not (terminal := shutil.which('x-terminal-emulator')):
                raise RuntimeError('이 시스템에서는 동봉 안내의 콘솔 실행 방법을 사용해 주세요.')
            args = [terminal, '-e', *args]
        self.relay = subprocess.Popen(args, cwd=ROOT, env=env, **options)
        self.status.setText('리허설 창을 열었어요. 공개할 답을 검토한 뒤 ‘공개’를 입력하세요. Ctrl+C로 중지해요.')

    @staticmethod
    def apply_agent_voice(config, field, env, key):
        agent = next((a for a in config['agents'] if a['id'] == config[field]), None)
        if agent and not agent['voice']:
            env[key] = '0'

    def start(self, stage, command, env, callback=None, *, live=None, input_text=None):
        process = QProcess(self)
        if os.name == 'nt':
            command = [sys.executable, str(HERE / 'ua_windows_job.py'), *(['--input'] if input_text is not None else []), *command]
        else:
            process.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
        self.process, self.stage, self.result, self.output = process, stage, callback, ''
        qenv = QProcessEnvironment()
        for key, value in env.items():
            qenv.insert(key, value)
        process.setProcessEnvironment(qenv)
        process.setWorkingDirectory(str(ROOT))
        self.last_timing.hide()
        self.aux_status.hide()
        self.aux_status.setAccessibleName('디스코드 음성 상태' if live == 'discord' else '방송 움직임 상태')
        self.motion_problem = False
        self.last_discord_status = None
        if env.get('NEWAI_LOG') == 'debug':
            def timing():
                for line in bytes(process.readAllStandardError()).splitlines():
                    try:
                        values = json.loads(line)
                        if values.get('newai') not in ('answer', 'voice_timing', 'voice_warm', 'tts_warm'):
                            continue
                        ms = values.get('total_ms', values.get('ms'))
                        if type(ms) is int and 0 <= ms <= 3_600_000:
                            self.last_timing.setText(f'개발 진단 · 최근 처리 시간 {ms:,} ms')
                            self.last_timing.show()
                    except (ValueError, AttributeError):
                        continue

            process.readyReadStandardError.connect(timing)
        else:
            process.setStandardErrorFile(QProcess.nullDevice())

        pending = b''

        def read():
            nonlocal pending
            raw = bytes(process.readAllStandardOutput())
            if callback:
                self.output = (self.output + raw.decode('utf-8', 'replace'))[-2048:]
            if not live:
                return
            lines = (pending + raw).split(b'\n')
            pending = lines.pop()[-2048:]
            for line in lines:
                text = line.decode('utf-8', 'replace').strip()
                if live in ('discord', 'discord-check') and text.startswith('NEWAI_STATUS '):
                    self.discord_update(text[13:], live)
                if live == 'auto' and not self.stopping_auto:
                    self.auto_update(text)

        process.readyReadStandardOutput.connect(read)
        if input_text is not None:
            def write_input():
                process.write(input_text.encode('utf-8'))
                process.closeWriteChannel()
            process.started.connect(write_input)
        process.finished.connect(lambda code, _: (read(), self.finished(process, code, live)))
        process.errorOccurred.connect(lambda error: self.finished(process, -1, live) if error == QProcess.ProcessError.FailedToStart else None)
        self.busy(True)
        self.stop.setText('이 단계 중지')
        self.status.setText(stage)
        process.start(command[0], command[1:])

    def auto_update(self, text):
        if code := AUTO_LINES.get(text):
            self.status.setText(AUTO_MESSAGES[code] if code in ('auto_ready', 'auto_ended') else
                                f'자동 출력 중 · {AUTO_MESSAGES[code]}')
            if code == 'auto_ready':
                self.progress.hide()
        if code := MOTION_LINES.get(text):
            # An accepted head signal must not hide a missing input or a mouth conflict.
            if code == 'vts_motion' and self.motion_problem:
                return
            self.motion_problem = code not in ('vts_connected', 'vts_motion', 'vts_permission_wait',
                                               'vts_inputs_restored', 'vts_mouth_restored')
            self.aux_status.setText(VTS_MESSAGES[code])
            self.aux_status.show()

    def discord_update(self, code, live):
        message = DISCORD_STATUS.get(code)
        if message is None:
            return
        self.last_discord_status = code
        if live == 'discord' and code.startswith('voice_'):
            self.aux_status.setText(message)
            self.aux_status.show()
        else:
            self.status.setText(message)
        if code == 'bot_ready':
            self.progress.hide()

    def finished(self, process, code, live):
        if self.process is not process:
            return
        self.process = None
        process.deleteLater()
        self.busy(False)
        if code == 0 and self.sequence:
            self.finished_steps.add(self.stage)
            self.call(self.next_step)
        elif self.result:
            self.call(lambda: self.result(code, self.output.strip()))
        else:
            self.sequence = None
            if live == 'auto':
                self.aux_status.hide()
                self.status.setText(AUTO_MESSAGES['auto_ended'] if self.stopping_auto or code == 0 else
                                    '자동 출력이 중단됐어요. YouTube 영상 ID, 모델과 출력 연결을 확인해 주세요.')
                self.stopping_auto = False
            elif live == 'discord':
                self.aux_status.hide()
                if self.last_discord_status not in ('bot_token', 'bot_connect', 'model_files', 'model_start_failed', 'model_timeout'):
                    self.status.setText('디스코드 봇이 종료됐어요.')
            elif live == 'discord-check':
                if self.last_discord_status in (None, 'model_loading', 'voice_loading', 'voice_ready', 'voice_check_running'):
                    self.status.setText('로컬 시험을 끝내지 못했어요. 다시 시험해 주세요.')
            else:
                self.status.setText(f'‘{self.stage}’ 단계에서 멈췄어요. 연결이나 설치 상태를 확인하고 다시 시도해 주세요.')

    def stop_task(self):
        self.sequence = self.result = None
        if self.stop.text() == '자동 출력 중지':
            self.stopping_auto = True
            self.status.setText('자동 출력을 중지하는 중이에요.')
        if self.process:
            if os.name != 'nt' and self.process.processId():
                try:
                    os.killpg(self.process.processId(), signal.SIGKILL)
                except ProcessLookupError:
                    pass
            self.process.kill()

    def closeEvent(self, event):
        self.file_timer.stop()
        self.scene.close()
        self.model_panel.job.stop()
        self.model_panel.key.clear()
        self.model_keys.session.clear()
        try:
            self.sync_settings()
            if not (self.settings.issue or self.settings.pending or self.settings.keep_draft) and self.values() != self.settings.current:
                self.save()
        except (OSError, RuntimeError):
            pass
        self.stop_task()
        if self.process:
            self.process.waitForFinished(1200)
        self.stop_service()
        super().closeEvent(event)


def create_panel(parent=None, **options):
    """Optional entry point for a future Ai Studio settings-page loader."""
    return StudioPanel(parent, **options)


if __name__ == '__main__':
    app = QApplication(sys.argv)
    window = create_panel()
    window.resize(660, 760)
    window.show()
    if '--smoke' in sys.argv:
        for index in range(window.tabs.count()):
            window.tabs.setCurrentIndex(index)
            app.processEvents()
        success = window.tabs.count() == 7 and window.isVisible()
        window.close()
        sys.exit(0 if success else 1)
    sys.exit(app.exec())
