"""Standalone NewAI panel for current Ai-project versions without a plugin loader."""
from copy import deepcopy
import os
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QFrame, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea,
                               QTabWidget, QVBoxLayout, QWidget)

from ua_action_panel import ActionPanel
from ua_live_notes import LIVE_NOTES
from ua_config import ConfigFile, ModelKeys, check_model, endpoint
from ua_lanes import Lane, kill_task
from ua_link_panel import LinkPanel
from ua_model_panel import ModelPanel, ModelPicker
from ua_panel import Job
from ua_scene_panel import ScenePanel
from ua_setup import (CONFIG, HERE, LEGACY, ROOT, TICKET, SECRETS, available_node, available_python, credential, discord_invite,
                      prepare_steps, builtin_presets, runtime_env, runtime_python, service_env)
from workbench_client import Workbench, WorkbenchError
from ua_updates import RELEASES, check as check_release
from workbench_tools import NODE_VERSION, install_node


STYLE = '''
QWidget { color: #21243d; background: #f3f2fa; font-size: 14px;
          font-family: Pretendard, "Malgun Gothic", "Apple SD Gothic Neo", "Noto Sans CJK KR", sans-serif; }
QWidget#bench, QWidget#bench QLabel { background: #272846; color: #f9f7ff; }
QLabel#title { font-size: 29px; font-weight: bold; }
QWidget#bench QLabel#ribbon { color: #dcd4ff; font-weight: bold; }
QLabel#status { background: #e6e2f4; padding: 10px; border-left: 3px solid #5a419c; }
QTabBar::tab { padding: 9px 12px; background: #e6e2f4; border-bottom: 2px solid #c6bedb; }
QTabBar::tab:selected { background: #fff; border-bottom: 3px solid #6045aa; font-weight: bold; }
QTabWidget#subtabs QTabBar::tab { padding: 6px 11px; }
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
QFrame#actionFlow, QFrame#liveReview { background: #eeeaf8; border: 1px solid #c8bddf; border-left: 4px solid #6045aa; }
QPlainTextEdit, QListWidget { background: #fff; color: #21243d; border: 1px solid #8d83a5; padding: 5px; }
QPlainTextEdit:focus, QListWidget:focus { border-color: #6045aa; }
QListWidget::item:selected { background: #ded4f7; color: #2c2058; }
QLabel#track { font-weight: 600; }
QFrame#signalBoard QLabel#trackState { color: #514969; }
QFrame#signalBoard QLabel#trackState[phase="processing"] { color: #4f398b; font-weight: bold; }
QFrame#signalBoard QLabel#trackState[phase="done"] { color: #1e6656; font-weight: bold; }
QFrame#signalBoard QLabel#trackState[phase="failed"] { color: #8a2a40; font-weight: bold; }
QFrame#signalBoard QLabel#trackState[phase="stopped"] { color: #75481c; font-weight: bold; }
QFrame#signalBoard QLabel#trackTime { font-family: "Consolas", monospace; color: #514969; font-size: 12px; }
'''
IDLE_CHOICES = {'normal': {'label': '보통'}, 'soft': {'label': '잔잔하게'}, 'off': {'label': '끔 · 립싱크만'}}
DISCORD_STATUS = json.loads((ROOT / 'discord-status.json').read_text(encoding='utf-8'))
VERSION = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))['version']


class StudioPanel(QWidget):
    def __init__(self, parent=None, *, settings=None, ticket=TICKET, audio_factory=None):
        super().__init__(parent)
        self.setWindowTitle(f'NewAI 작업대 · v{VERSION}')
        self.setWindowIcon(QIcon(str(ROOT / 'NewAI.ico')))
        self.setStyleSheet(STYLE)
        self.settings = settings if settings is not None else ConfigFile(CONFIG, LEGACY)
        self.config = deepcopy(self.settings.current)
        self.ticket = ticket
        self.model_keys = ModelKeys()
        self.tools_job, self.release_job = Job(self), Job(self)
        self.entries = {}
        self.buttons = []
        self.process = None
        self.sequence = None
        self.resume_key = None
        self.finished_steps = set()
        self.result = None
        self.stage = ''
        self.output = ''
        self.broadcast_connected = self.broadcast_has_motion = self.broadcast_ready = False
        self.broadcast_rehearsal = self.broadcast_console = self.broadcast_retryable = False
        self.broadcast_pair = self.broadcast_phase = ''
        self.pending_relay = None
        self.draft_id = None
        self.discord_lane = Lane(self, line=self.discord_line, ended=self.discord_ended)
        self.broadcast_lane = Lane(self, line=lambda text: self.live_line(text, broadcast=True), ended=self.broadcast_ended)
        self.motion_lane = Lane(self, line=self.live_line, ended=self.motion_ended)
        self.service = None
        self.service_config = None
        self.service_launch = None
        self.service_credential_version = None
        self.credential_version = 0
        self.agent_widgets = []
        self.unsaved = set()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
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
        self.tabs.setUsesScrollButtons(False)
        self.tabs.tabBar().setAccessibleName('작업대 메뉴')
        layout.addWidget(self.tabs, 1)
        self.status = self.label('처음이라면 실행 준비에서 Python과 Node.js를 확인해 주세요.', 'status')
        self.status.setAccessibleName('설치 및 연결 상태')
        layout.addWidget(self.status)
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
        self.broadcast_tabs = self.group('방송 설정')
        self.output_tab()
        self.apps_tab()
        self.minecraft_tab()
        scene_tab = self.tab('SMD 장면', '가상 상황을 참고하는 비공개 장면이에요. 마이크·스피커는 직접 실행할 때만 사용해요.')
        self.scene = ScenePanel(self, *scene_tab, **({'audio_factory': audio_factory} if audio_factory else {}))
        self.actions = ActionPanel(self, *self.tab('대화·행동', '동작 예제로 먼저 연습하거나, 유아에게 로컬로 말을 걸어 보세요.'))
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

    def group(self, name):
        tabs = QTabWidget()
        tabs.setObjectName('subtabs')
        tabs.setUsesScrollButtons(False)
        tabs.tabBar().setExpanding(False)
        tabs.tabBar().setAccessibleName(name + ' 하위 메뉴')
        self.tabs.addTab(tabs, name)
        return tabs

    def tab(self, name, intro, *, tabs=None):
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
        (self.tabs if tabs is None else tabs).addTab(outer, name)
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
        self.agent_tabs = self.group('에이전트')
        layout, form, footer = self.tab('프로필', '기본 유아는 그대로 쓸 수 있어요. 다른 이름과 말투를 쓰려면 에이전트를 추가하세요.',
                                        tabs=self.agent_tabs)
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
        self.model_panel = ModelPanel(self, *self.tab('모델 연결', '연결을 등록한 뒤 모델 목록과 실제 답변을 따로 시험해요.',
                                                     tabs=self.agent_tabs))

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
        self.tools_check = self.button(layout, '감지된 실행 도구 확인', self.detect_tools, managed=False)
        self.button(layout, '유아와 대화·행동 열기', lambda: self.tabs.setCurrentIndex(self.tabs.count() - 1))
        links = QHBoxLayout()
        layout.addLayout(links)
        self.button(links, 'Python 3.11 공식 설치 안내',
                    lambda: QDesktopServices.openUrl(QUrl('https://www.python.org/downloads/release/python-3119/')))
        if os.name == 'nt':
            self.node_download = self.button(links, 'Node.js 내려받기', self.download_node, managed=False)
        else:
            self.node_download = None
            self.button(links, '공식 Node.js 설치 안내', lambda: QDesktopServices.openUrl(QUrl('https://nodejs.org/en/download')))
        self.tools_status = self.label('도구가 없다면 공식 설치 안내를 열어 주세요. 음성 재생에만 FFmpeg의 ffplay가 필요해요.', 'note')
        layout.addWidget(self.tools_status)
        releases = QHBoxLayout()
        layout.addLayout(releases)
        self.release_button = self.button(releases, '최신 정식 버전 확인', self.check_release, managed=False)
        self.button(releases, '출시 페이지 열기', lambda: QDesktopServices.openUrl(QUrl(RELEASES)), managed=False)
        self.release_state = self.label(f'현재 v{VERSION} · 업데이트를 자동으로 설치하지 않아요.', 'readout')
        layout.addWidget(self.release_state)
        layout.addStretch()
        self.button(footer, '모델과 연결 도구 준비', self.prepare, primary=True)
        actions = QHBoxLayout()
        footer.addLayout(actions)
        self.button(actions, '개인 설정 저장', self.save_preferences)
        self.button(actions, '공통 처리 중지', self.stop_service)

    def output_tab(self):
        layout, form, footer = self.tab('출력·진행석', '처음에는 리허설을 열어 보세요. YouTube 영상 ID 없이 질문하고, 승인해도 OBS·음성·캐릭터에는 보내지 않아요.',
                                        tabs=self.broadcast_tabs)
        review = QFrame()
        review.setObjectName('liveReview')
        review_layout = QVBoxLayout(review)
        review_layout.addWidget(self.label('방송 진행석', 'sectionTitle'))
        self.broadcast_mode = self.label('연결 안 됨 · 작업대에서 진행', 'note')
        review_layout.addWidget(self.broadcast_mode)
        self.broadcast_status = self.label('리허설 또는 실제 연결을 시작해 주세요.', 'readout')
        review_layout.addWidget(self.broadcast_status)
        self.cli_copy = self.button(review_layout, 'Ai-project CLI 연결 코드 복사', self.copy_cli, managed=False)
        self.cli_copy.hide()
        self.broadcast_input = QLineEdit()
        self.broadcast_input.setAccessibleName('방송 진행자 입력')
        self.broadcast_input.setPlaceholderText('예: 첫 방송에 어울리는 인사를 해 주세요.')
        self.broadcast_input.setMaxLength(420)
        review_layout.addWidget(self.broadcast_input)
        inputs = QHBoxLayout()
        review_layout.addLayout(inputs)
        self.broadcast_send = self.button(inputs, '진행자로 보내기', self.broadcast_talk, managed=False)
        self.viewer_send = self.button(inputs, '가상 시청자로 보내기', lambda: self.broadcast_talk(viewer=True), managed=False)
        self.broadcast_input.returnPressed.connect(self.broadcast_send.click)
        self.broadcast_draft = self.label('답변 초안이 여기에 나와요.', 'note')
        self.broadcast_draft.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        review_layout.addWidget(self.broadcast_draft)
        controls = QHBoxLayout()
        review_layout.addLayout(controls)
        self.broadcast_approve = self.button(controls, '이 답만 내보내기', lambda: self.broadcast_review(True), managed=False)
        self.broadcast_reject = self.button(controls, '내보내지 않기', lambda: self.broadcast_review(False), managed=False)
        waiting = QHBoxLayout()
        review_layout.addLayout(waiting)
        self.cancel_answer = self.button(waiting, '이번 답변 취소', lambda: self.broadcast_lane.send({'op': 'cancel'}), managed=False)
        self.retry_answer = self.button(waiting, '마지막 질문 다시 보내기', self.broadcast_retry, managed=False)
        self.broadcast_controls()
        layout.insertWidget(1, review)
        self.agent_row(form, 'broadcast_agent')
        form.addRow(self.label('실제 방송 연결에만 사용하는 설정', 'sectionTitle'))
        self.row(form, 'obs', 'OBS 자막 사용')
        self.row(form, 'obs_port', 'OBS 포트')
        self.row(form, 'obs_source', 'OBS 텍스트 소스 이름')
        self.row(form, 'secret_obs', 'OBS 비밀번호', secret=True)
        self.row(form, 'voice', '로컬 합성 음성 사용')
        self.row(form, 'vts', 'VTube Studio 움직임 사용')
        self.row(form, 'vts_port', 'VTube Studio 포트')
        self.row(form, 'vts_idle', '대기 움직임 강도', choices=IDLE_CHOICES)
        self.row(form, 'video', 'YouTube 영상 ID (채팅을 받는 경우)')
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
        self.auto_start = self.button(layout, '실제 연결 · 이번에만 자동 출력', lambda: self.launch_relay(automatic=True))
        layout.addStretch()
        self.cli_owner = QCheckBox('이번 연결은 Ai-project CLI에서 진행·승인')
        footer.addWidget(self.cli_owner)
        starts = QHBoxLayout()
        footer.addLayout(starts)
        self.button(starts, '리허설 시작', lambda: self.launch_relay(rehearsal=True), primary=True)
        self.button(starts, '실제 연결 · 수동 승인', self.launch_relay)
        self.broadcast_stop = self.button(starts, '이 연결 중지', self.stop_broadcast, managed=False)
        self.broadcast_stop.setEnabled(False)
        self.cli_owner.toggled.connect(lambda checked: self.auto_start.setDisabled(checked))

    def discord_tab(self):
        layout, form, footer = self.tab('디스코드', '봇은 시작 명령을 보낸 사람의 말만 들어요. 녹음은 남기지 않고, 답변은 채널에 있는 사람이 함께 들어요.')
        self.agent_row(form, 'discord_agent')
        self.discord_state = self.label('디스코드 봇이 꺼져 있어요.', 'readout')
        self.discord_audio_state = self.label('', 'note')
        layout.insertWidget(1, self.discord_state)
        layout.insertWidget(2, self.discord_audio_state)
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
        self.discord_stop = self.button(footer, '디스코드 봇 중지', self.discord_lane.stop, managed=False)
        self.discord_stop.setEnabled(False)

    def apps_tab(self):
        layout, form, footer = self.tab('Ai-project', '파일 설치 없이 연결을 시험할 수 있어요. CLI로 진행하려는 경우에만 별도 명령을 추가해요.',
                                        tabs=self.broadcast_tabs)
        self.agent_row(form, 'ai_agent')
        self.link_panel = LinkPanel(self, layout, form, footer)

    def values(self):
        values = {}
        for key in self.config:
            if key == 'agents':
                values[key] = [a for a in self.config[key] if a['id'] not in self.unsaved]
                continue
            if key not in self.entries:
                values[key] = self.config[key]
                continue
            widget = self.entries[key]
            values[key] = (widget.isChecked() if isinstance(widget, QCheckBox) else widget.currentData()
                           if isinstance(widget, QComboBox) else widget.text().strip())
        return values

    def minecraft_tab(self):
        layout, form, footer = self.tab('마인크래프트', '자바 에디션에서 월드를 열고 LAN에 공개한 뒤, 표시된 포트를 입력하세요. 같은 컴퓨터에서만 접속해요.', tabs=self.broadcast_tabs)
        self.game_lane = Lane(self, line=self.game_line, ended=self.game_ended)
        self.game_pending = None
        self.game_port = QLineEdit('55916')
        self.game_name = QLineEdit()
        self.game_name.setPlaceholderText('비워 두면 자동으로 정해요')
        self.game_agent = self.label('')
        picker = self.entries['broadcast_agent']
        picker.currentTextChanged.connect(self.game_agent.setText)
        form.addRow('방송 에이전트', self.game_agent)
        form.addRow('LAN 포트', self.game_port)
        form.addRow('게임 닉네임', self.game_name)
        layout.addWidget(self.label('출력·진행석에서 에이전트를 선택하세요. 변경한 설정은 공통 처리를 다시 시작할 때 적용돼요.'))
        layout.addWidget(self.label('플레이 방식', 'sectionTitle'))
        layout.addWidget(self.label('조용할 때는 주변을 탐험해요. 가까이 온 플레이어와 채팅에 반응하고, 적이 다가오면 먼저 피해요.'))
        layout.addWidget(self.label('게임에서 이름을 부르거나 “!ua 지금 뭐 해?”라고 물어보세요. “!ua 이리 와”라고 하면 가까운 곳에서 다가와요.'))
        layout.addWidget(self.label('게임 채팅 답변은 월드에 바로 보여요. 외부 모델을 선택했다면 게임 질문과 주변 상황도 해당 모델에 보내요. 방송 자막·음성 승인은 별도예요.', 'note'))
        layout.addStretch()
        self.game_status = self.label('꺼짐 · 처음 켤 때만 Mindcraft와 실행 도구를 내려받아요.', 'readout')
        footer.addWidget(self.game_status)
        self.game_button = self.button(footer, '플레이 켜기', self.toggle_game, primary=True, managed=False)

    def game_line(self, text):
        if text.startswith('NEWAI_GAME '):
            self.game_status.setText(text[11:][:180])
        elif text.startswith('NEWAI_PLAY ') and not self.broadcast_rehearsal:
            self.broadcast_lane.send({'op': 'play', 'kind': text[11:]})

    def game_ended(self, code, stopped):
        self.game_pending = None
        if not self.broadcast_rehearsal:
            self.broadcast_lane.send({'op': 'play', 'kind': ''})
        self.game_button.setText('플레이 켜기')
        self.game_button.setEnabled(True)
        self.game_name.setEnabled(True)
        self.game_port.setEnabled(True)
        if stopped:
            self.game_status.setText('꺼짐 · 게임 연결을 닫았어요.')
        elif code != 2:
            self.game_status.setText('연결 종료 · 월드와 포트를 확인한 뒤 다시 켜 주세요.')

    def stop_game(self):
        if self.game_lane.process:
            self.game_button.setEnabled(False)
            self.game_status.setText('게임 연결을 닫고 있어요.')
            self.game_lane.stop()
        elif self.game_pending:
            self.game_ended(0, True)

    def toggle_game(self):
        if self.game_pending or self.game_lane.process:
            self.stop_game()
            return
        port = self.game_port.text().strip()
        if not re.fullmatch('[0-9]{1,5}', port) or not 1 <= int(port) <= 65535:
            raise RuntimeError('LAN 포트는 1부터 65535까지의 숫자로 입력해 주세요.')
        name = self.game_name.text().strip()
        if name and not re.fullmatch('[a-zA-Z0-9_]{3,16}', name):
            raise RuntimeError('게임 닉네임은 영문, 숫자, 밑줄로 3~16자까지 쓸 수 있어요.')
        config = self.save()
        agent = config['broadcast_agent']
        name = name or ('NewAI_UA' if agent == 'ua' else 'NewAI_' + re.sub('[^a-zA-Z0-9_]', '', agent)[:10])
        node = available_node(config['node'])
        if self.service is None:
            self.start_service(snapshot=config)
        elif self.service_config is None:
            raise RuntimeError('공통 처리 준비가 끝나면 다시 켜 주세요.')
        agent_name = self.game_agent.text()
        def launch():
            self.game_pending = None
            env = self.shared_env(config, self.environ(config))
            self.game_lane.start([node, str(ROOT / 'model/mindcraft.mjs'), port, name, agent_name], env, ROOT, stream=True)
        if self.service_config is None:
            self.game_pending = launch
        else:
            launch()
        self.game_button.setText('플레이 끄기')
        self.status.setText('게임만 끄려면 마인크래프트 탭에서 플레이 끄기를 누르세요.')
        self.game_port.setEnabled(False)
        self.game_name.setEnabled(False)
        self.game_status.setText('에이전트와 게임 연결을 준비하고 있어요.')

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
        self.actions.load_bindings()
        self.actions.configure()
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

    def update_action_bindings(self, bindings):
        saved = self.settings.save({**self.settings.current, 'action_bindings': bindings})
        self.config['action_bindings'] = saved['action_bindings']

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
        self.game_agent.setText(self.entries['broadcast_agent'].currentText())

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

    def choose_tool(self, key):
        title = 'Python 실행 파일 선택' if key == 'python' else 'Node.js 실행 파일 선택'
        if file := QFileDialog.getOpenFileName(self, title, filter='실행 파일 (*.exe)' if os.name == 'nt' else '모든 파일 (*)')[0]:
            self.entries[key].setText(file)
            self.detect_tools()

    def detect_tools(self):
        if self.tools_job.busy:
            return
        config = self.values()
        self.tools_status.setText('이 컴퓨터의 실행 도구를 확인하고 있어요…')
        self.tool_buttons(False)

        def work(cancel, _):
            summary = []
            for name, key, find in [('Python 3.11', 'python', available_python), ('Node.js 24', 'node', available_node)]:
                if cancel.is_set():
                    raise InterruptedError()
                try:
                    find(config[key])
                except (RuntimeError, OSError, subprocess.SubprocessError):
                    summary.append(f'{name}을 찾지 못했어요. 파일을 선택하거나 공식 설치를 준비해 주세요.')
                else:
                    summary.append(f'{name} 사용 가능')
            return '\n'.join(summary)

        def done(state, value):
            self.tool_buttons(True)
            if state == 'done':
                self.tools_status.setText(value)

        self.tools_job.start(work, done)

    def tool_buttons(self, enabled):
        self.tools_check.setEnabled(enabled)
        if self.node_download:
            self.node_download.setEnabled(enabled)

    def download_node(self):
        if self.tools_job.busy or self.process or self.service:
            raise RuntimeError('실행 준비와 공통 처리를 먼저 중지해 주세요.')
        if QMessageBox.question(self, '공식 Node.js 받기', f'공식 Windows x64 Node.js {NODE_VERSION}을 이 사용자 폴더에 내려받을까요? 기존 설치와 시스템 경로는 바꾸지 않아요.',
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.tool_buttons(False)
        self.tools_status.setText('공식 Node.js를 받고 파일을 확인하는 중이에요…')

        def installed(state, _):
            self.tool_buttons(True)
            if state == 'done':
                self.entries['node'].clear()
                self.detect_tools()
            elif state == 'failed':
                self.tools_status.setText('Node.js를 준비하지 못했어요. 인터넷 또는 기존 사용자 폴더 설치를 확인하고 다시 시도해 주세요.')

        self.tools_job.start(lambda cancel, _: install_node(cancel), installed)

    def check_release(self):
        if self.release_job.busy:
            return
        self.release_state.setText(f'현재 v{VERSION} · GitHub의 최신 정식 버전을 확인하는 중이에요…')
        self.release_button.setEnabled(False)

        def done(state, result):
            self.release_button.setEnabled(True)
            if state != 'stopped':
                self.release_state.setText(str(result))

        self.release_job.start(lambda *_: check_release(VERSION), done)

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
        launch = {'event': event, 'key': None, 'config': self.service_settings(config), 'credentials': self.credential_version}
        self.service_launch = launch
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
                    self.service_config = launch['config']
                    self.service_credential_version = launch['credentials']
                    self.service_status.setText('공통 처리 켜짐 · 대화, 디스코드, 방송, Ai-project에서 함께 써요.')
                    self.service_button.setText('공통 처리 중지')
                    if self.game_pending:
                        self.call(self.game_pending)
                        if not self.game_lane.process:
                            self.game_ended(1, False)
                    if self.pending_relay:
                        relay, self.pending_relay = self.pending_relay, None
                        relay()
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
                if self.pending_relay:
                    self.pending_relay = None
                    self.broadcast_ended(1, False, fallback='start_model')
                else:
                    self.stop_broadcast()
                self.discord_lane.stop()
                self.stop_game()
                if self.link_panel.link:
                    self.link_panel.close()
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

    def service_client(self, name, agent=None, *, snapshot=None):
        if self.service is None:
            self.start_service(snapshot=snapshot or self.settings.current)
        launch, ticket = self.service_launch, self.ticket
        if snapshot is not None and (launch['config'] != self.service_settings(snapshot) or
                                     launch['credentials'] != self.credential_version):
            raise RuntimeError('설정이 바뀌었어요. 실행 준비에서 공통 처리를 중지한 뒤 다시 시작해 주세요.')

        def connect(cancel):
            while not launch['event'].wait(.05):
                if cancel.is_set():
                    raise InterruptedError()
            if cancel.is_set():
                raise InterruptedError()
            if not (key := launch['key']):
                raise RuntimeError('공통 처리를 열지 못했어요. 실행 준비에서 Node.js와 연결 도구를 확인해 주세요.')
            client = Workbench(ticket, name, agent)
            client.session_key = key
            return client
        return connect

    def scene_client(self):
        return self.service_client('smd')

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
            self.auto_start.setDisabled(self.cli_owner.isChecked())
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
        if any(lane.process for lane in (self.broadcast_lane, self.discord_lane, self.motion_lane)):
            raise RuntimeError('준비 전에 열려 있는 방송·디스코드·동작 연결을 먼저 중지해 주세요.')
        key = (config['python'], config['node'], builtin_presets(config), config['voice'], config['discord_voice'], scene_presets, scene_voice)
        if key != self.resume_key or not runtime_python(selected=config['python']).is_file():
            self.finished_steps.clear()
        self.resume_key = key
        node = available_node(config['node'])
        self.sequence = iter(prepare_steps(config, node=node, scene_presets=scene_presets, scene_voice=scene_voice))
        self.sequence_env = self.environ(config)
        path_key = next((key for key in self.sequence_env if key.upper() == 'PATH'), 'PATH')
        self.sequence_env[path_key] = str(Path(node).parent) + os.pathsep + self.sequence_env.get(path_key, os.defpath)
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
            if self.motion_lane.process or (self.broadcast_has_motion and self.broadcast_lane.process):
                raise RuntimeError('이미 열려 있는 VTube Studio 연결을 닫은 뒤 움직임을 시험해 주세요.')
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
        if self.discord_lane.process:
            raise RuntimeError('디스코드 봇이 이미 실행 중이에요.')
        config = self.save()
        self.checked_python()
        env = self.shared_env(config, self.environ(config, 'discord'))
        self.apply_agent_voice(config, 'discord_agent', env, 'NEWAI_VOICE')
        env['NEWAI_STUDIO'] = '1'
        command = self.job_command([available_node(config['node']), str(ROOT / 'index.js')])
        self.discord_state.setText('디스코드 봇을 연결하고 있어요…')
        self.discord_audio_state.clear()
        self.last_discord_status = None
        self.discord_stop.setEnabled(True)
        self.discord_lane.start(command, env, ROOT)

    def discord_line(self, line):
        if not line.startswith('NEWAI_STATUS '):
            return
        code = line[13:].strip()
        if code in DISCORD_STATUS:
            self.last_discord_status = code
            (self.discord_audio_state if code.startswith('voice_') else self.discord_state).setText(DISCORD_STATUS[code])

    def discord_ended(self, code, requested):
        self.discord_stop.setEnabled(False)
        self.discord_audio_state.clear()
        if requested or code == 0 or getattr(self, 'last_discord_status', None) not in (
                'bot_token', 'bot_connect', 'model_files', 'model_start_failed', 'model_timeout'):
            self.discord_state.setText('디스코드 봇이 종료됐어요.' if requested or code == 0 else
                                       '디스코드 봇이 멈췄어요. 토큰과 실행 준비를 확인해 주세요.')

    def check_discord(self, kind):
        config = self.save()
        self.checked_python()
        env = self.environ(config)
        if kind == 'text' or self.service_config is not None:
            self.shared_env(config, env)
        env['NEWAI_STUDIO'] = '1'
        self.start('디스코드용 로컬 도구 시험 중…', [available_node(config['node']), str(ROOT / 'index.js'), f'--check-{kind}'],
                   env, live='discord-check')

    def launch_relay(self, *, rehearsal=False, automatic=False):
        if self.broadcast_lane.process or self.pending_relay:
            raise RuntimeError('방송 연결이 이미 열려 있어요. 다른 모드로 시작하려면 먼저 방송만 중지해 주세요.')
        config = self.save()
        console = self.cli_owner.isChecked()
        if automatic and (rehearsal or console):
            raise RuntimeError('리허설과 CLI 연결은 수동 승인만 사용해요.')
        flags = ['--rehearsal'] if rehearsal else [f'--{key}' for key in ('obs', 'voice', 'vts') if config[key]]
        if console:
            flags.append('--console')
        voice_env = {}
        self.apply_agent_voice(config, 'broadcast_agent', voice_env, 'NEWAI_VOICE')
        if voice_env.get('NEWAI_VOICE') == '0' and '--voice' in flags:
            raise RuntimeError('방송에 선택한 에이전트의 음성을 켜거나 방송 음성 사용을 꺼 주세요.')
        video = '' if rehearsal else self.entries['video'].text().strip()
        if video:
            if not re.fullmatch(r'[A-Za-z0-9_-]{11}', video):
                raise RuntimeError('YouTube 주소 대신 영상 ID 11글자를 넣어 주세요.')
            flags.extend(['--video-id', video])
        if automatic:
            if not video or not (config['obs'] or config['voice']):
                raise RuntimeError('자동 출력은 YouTube 영상 ID와 OBS 자막 또는 음성을 켠 뒤 사용할 수 있어요.')
            if QMessageBox.question(self, '이번 연결에서 자동 출력',
                                    '새 !ua 질문에 대한 답을 한 건씩 승인하지 않고 내보내요. '
                                    '욕설 검사가 모든 표현을 막는 것은 아니에요. 이번 연결에서만 시작할까요?',
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            flags.append('--auto')
        if not (rehearsal or video or any(config[key] for key in ('obs', 'voice', 'vts'))):
            raise RuntimeError('실제 연결은 YouTube 영상 ID 또는 출력 장치가 필요해요. 연결 없이 시험하려면 리허설을 시작해 주세요.')
        command = self.job_command([self.checked_python(), '-u', str(HERE / 'ua_live.py'), *flags], stream=True)
        env = self.environ(config, 'obs' if not rehearsal and config['obs'] else '')
        settings = self.service_settings(config)
        if self.service and (self.service_launch['config'] != settings or
                             self.service_launch['credentials'] != self.credential_version):
            raise RuntimeError('설정이 바뀌었어요. 실행 준비에서 공통 처리를 중지한 뒤 다시 시작해 주세요.')
        if not rehearsal and config['vts'] and self.motion_lane.process:
            raise RuntimeError('대화·행동에서 VTube Studio 시험 연결을 먼저 닫아 주세요.')
        if not self.service:
            self.start_service(snapshot=config)
        self.broadcast_rehearsal, self.broadcast_console = rehearsal, console
        self.broadcast_has_motion = not rehearsal and config['vts']
        self.broadcast_mode.setText(('비송출 리허설 · 장비 연결 없음' if rehearsal else '실제 연결 · ' + ('시청자 자동 답변' if automatic else '수동 승인')) +
                                    (' · Ai-project CLI' if console else ' · 작업대'))
        self.broadcast_status.setText('모델과 연결을 준비하고 있어요. 아직 내보내지 않아요.')
        self.cli_owner.setEnabled(False)
        self.broadcast_stop.setEnabled(True)

        def launch():
            try:
                self.shared_env(config, env)
                self.broadcast_lane.start(command, env, ROOT, stream=True)
                self.actions.configure()
            except (OSError, RuntimeError, ValueError):
                self.broadcast_ended(1, False, fallback='start_model')
                raise

        if self.service_config is None:
            self.pending_relay = lambda: self.call(launch)
        else:
            launch()

    def stop_broadcast(self):
        if self.pending_relay:
            self.pending_relay = None
            self.broadcast_ended(0, True)
        if self.broadcast_lane.process:
            self.broadcast_ready = self.broadcast_connected = False
            self.clear_draft()
            self.clear_cli()
            self.broadcast_status.setText('이 연결만 중지하는 중이에요…')
            self.broadcast_lane.stop()
            if self.broadcast_has_motion:
                self.actions.connection_closed()

    def broadcast_ended(self, code, requested, fallback='start_error'):
        motion = self.broadcast_has_motion
        self.broadcast_ready = self.broadcast_connected = self.broadcast_has_motion = False
        self.broadcast_rehearsal = self.broadcast_console = self.broadcast_retryable = False
        self.broadcast_stop.setEnabled(False)
        self.cli_owner.setEnabled(True)
        self.broadcast_input.clear()
        self.clear_draft()
        self.clear_cli()
        if motion:
            self.actions.connection_closed()
        self.broadcast_mode.setText('연결 안 됨 · 작업대에서 진행')
        if requested or self.broadcast_phase not in ('start_model', 'start_obs', 'chat_error', 'console_left', 'disconnected', 'busy', 'timed_out'):
            self.broadcast_status.setText('연결을 닫았어요.' if requested or code == 0 else LIVE_NOTES[fallback])
        self.broadcast_phase = ''
        self.actions.configure()

    def clear_cli(self):
        clipboard = QApplication.clipboard()
        if self.broadcast_pair and clipboard.text() == self.broadcast_pair:
            clipboard.clear()
        self.broadcast_pair = ''
        self.cli_copy.hide()

    def copy_cli(self):
        if self.broadcast_pair:
            QApplication.clipboard().setText(self.broadcast_pair)
            self.broadcast_status.setText('연결 코드를 복사했어요. Ai-project CLI에서 /run newai_broadcast를 입력하고 붙여 넣어 주세요.')

    def broadcast_controls(self):
        local = self.broadcast_ready and not self.broadcast_console
        waiting = self.broadcast_phase in ('queued', 'loading', 'generating', 'auto_retry', 'emitting', 'cancelling')
        idle = local and not waiting and not self.draft_id
        self.broadcast_input.setEnabled(idle)
        self.broadcast_send.setEnabled(idle)
        self.viewer_send.setVisible(self.broadcast_rehearsal and not self.broadcast_console)
        self.viewer_send.setEnabled(idle)
        self.cancel_answer.setEnabled(local and (waiting and self.broadcast_phase != 'cancelling' or bool(self.draft_id)))
        self.retry_answer.setEnabled(idle and self.broadcast_retryable)
        self.broadcast_approve.setEnabled(local and bool(self.draft_id))
        self.broadcast_reject.setEnabled(local and bool(self.draft_id))

    def clear_draft(self):
        self.draft_id = None
        self.broadcast_draft.setText('다음 답변 초안을 기다려요.')
        self.broadcast_controls()

    def broadcast_review(self, approve):
        if not self.broadcast_console and self.draft_id and self.broadcast_lane.send({'op': 'review', 'id': self.draft_id, 'approve': approve}):
            self.broadcast_phase = 'emitting' if approve else 'cancelling'
            self.clear_draft()

    def broadcast_talk(self, *, viewer=False):
        if not self.broadcast_send.isEnabled() or (viewer and not self.broadcast_rehearsal):
            return
        if not (text := self.broadcast_input.text().strip()):
            self.broadcast_status.setText('보낼 질문을 입력해 주세요.')
        elif self.broadcast_lane.send({'op': 'viewer' if viewer else 'talk', 'text': text}):
            self.broadcast_input.clear()
            self.set_broadcast_phase('queued')

    def broadcast_retry(self):
        if self.retry_answer.isEnabled() and self.broadcast_lane.send({'op': 'retry'}):
            self.set_broadcast_phase('queued')

    def set_broadcast_phase(self, code, retry=False):
        self.broadcast_phase, self.broadcast_retryable = code, retry
        self.broadcast_status.setText(LIVE_NOTES[code])
        if code == 'queued':
            self.broadcast_draft.setText('다음 답변 초안을 기다려요.')
        self.broadcast_controls()

    def toggle_motion(self):
        if self.broadcast_has_motion:
            raise RuntimeError('방송 출력 연결에서 VTube Studio를 사용해 주세요.')
        if self.motion_lane.process:
            self.motion_lane.stop()
            self.actions.connection_closed()
            return
        config = self.save()
        command = self.job_command([self.checked_python(), '-u', str(HERE / 'ua_live.py'), '--motion-only', '--vts'], stream=True)
        self.actions.motion_status.setText('VTube Studio 시험 연결을 여는 중이에요…')
        self.motion_lane.start(command, self.environ(config), ROOT, stream=True)
        self.actions.configure()

    def motion_ended(self, code, requested):
        self.actions.connection_closed()
        if not requested and code:
            self.actions.motion_status.setText('시험 연결을 열지 못했어요. 실행 도구와 VTube Studio를 준비해 주세요.')

    def action_lane(self):
        if self.broadcast_lane.process and self.broadcast_has_motion:
            return self.broadcast_lane
        if self.motion_lane.process:
            return self.motion_lane
        return None

    def send_action(self, data):
        lane = self.action_lane()
        return lane.send(data) if lane else False

    def live_line(self, line, *, broadcast=False):
        if not line.startswith('NEWAI_LIVE '):
            return
        try:
            data = json.loads(line[11:])
            kind = data.get('event')
        except (ValueError, AttributeError):
            return
        if broadcast and kind == 'audience' and not self.broadcast_rehearsal and self.game_lane.process:
            self.game_lane.send({'op': 'audience', 'intent': data.get('intent')})
        elif kind in ('actions', 'catalog', 'motion') and (not broadcast or self.broadcast_has_motion):
            self.actions.motion_event(data)
        elif broadcast and kind == 'ready':
            self.broadcast_ready = True
            self.broadcast_connected = data.get('live') is True and self.broadcast_has_motion and not self.broadcast_console
            if data.get('remote'):
                self.broadcast_mode.setText(self.broadcast_mode.text() + ' · 허용된 외부 모델 사용')
            self.broadcast_phase = ''
            self.broadcast_status.setText('Ai-project CLI에서 연결 코드를 입력해 주세요.' if self.broadcast_console else '질문을 보내고 답변을 검토해 보세요.')
            self.broadcast_approve.setText('리허설에서 확인' if self.broadcast_rehearsal else '이 답만 내보내기')
            self.broadcast_reject.setText('초안 거절')
            self.broadcast_controls()
            self.actions.configure()
        elif broadcast and kind == 'pair' and self.broadcast_console:
            self.broadcast_pair = data['code']
            self.cli_copy.show()
        elif broadcast and kind == 'paired':
            self.clear_cli()
            self.broadcast_status.setText('Ai-project CLI에서만 질문을 보내고 답을 승인할 수 있어요.')
        elif broadcast and kind == 'draft':
            self.draft_id = data['id']
            self.broadcast_phase = 'review'
            source = ('가상 시청자' if self.broadcast_rehearsal else '시청자') if data.get('source') == 'viewer' else '진행자'
            self.broadcast_status.setText(f'{source} 답변 · ' + ('CLI에서 초안을 검토해 주세요.' if self.broadcast_console else '초안을 확인하고 승인하거나 거절해 주세요.'))
            self.broadcast_draft.setText(data['text'])
            self.broadcast_controls()
        elif broadcast and kind == 'draft_closed' and data['id'] == self.draft_id:
            self.clear_draft()
        elif broadcast and kind == 'status' and data.get('code') in LIVE_NOTES:
            self.set_broadcast_phase(data['code'], data.get('retry') is True)
        elif broadcast and kind == 'preview':
            self.broadcast_draft.setText(data['text'])

    @staticmethod
    def apply_agent_voice(config, field, env, key):
        agent = next((a for a in config['agents'] if a['id'] == config[field]), None)
        if agent and not agent['voice']:
            env[key] = '0'

    def helper_python(self):
        return available_python(self.entries['python'].text().strip()) if getattr(sys, 'frozen', False) else sys.executable

    def job_command(self, command, *, stream=False, single=False):
        if os.name != 'nt':
            return command
        mode = ['--stream'] if stream else ['--input'] if single else []
        return [self.helper_python(), str(HERE / 'ua_windows_job.py'), *mode, *command]

    def start(self, stage, command, env, callback=None, *, live=None, input_text=None):
        if self.process:
            raise RuntimeError('실행 준비의 이전 작업을 먼저 마쳐 주세요.')
        command = self.job_command(command, single=input_text is not None)
        process = QProcess(self)
        if os.name != 'nt':
            process.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
        self.process, self.stage, self.result, self.output = process, stage, callback, ''
        qenv = QProcessEnvironment()
        for key, value in env.items():
            qenv.insert(key, value)
        process.setProcessEnvironment(qenv)
        process.setWorkingDirectory(str(ROOT))
        self.last_timing.hide()
        self.last_check_status = None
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
                if live == 'discord-check' and text.startswith('NEWAI_STATUS ') and text[13:] in DISCORD_STATUS:
                    self.last_check_status = text[13:]
                    self.status.setText(DISCORD_STATUS[self.last_check_status])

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
            if live == 'discord-check':
                if self.last_check_status in (None, 'model_loading', 'voice_loading', 'voice_ready', 'voice_check_running'):
                    self.status.setText('로컬 시험을 끝내지 못했어요. 다시 시험해 주세요.')
            else:
                self.status.setText(f'‘{self.stage}’ 단계에서 멈췄어요. 연결이나 설치 상태를 확인하고 다시 시도해 주세요.')

    def stop_task(self):
        self.sequence = self.result = None
        if self.process:
            kill_task(self.process)

    def closeEvent(self, event):
        self.file_timer.stop()
        self.tools_job.stop()
        self.release_job.stop()
        self.scene.close()
        self.actions.reset_chat()
        self.actions.demo.stop()
        self.pending_relay = None
        self.clear_cli()
        self.link_panel.close()
        self.game_pending = None
        self.game_lane.shutdown()
        for lane in (self.broadcast_lane, self.motion_lane, self.discord_lane):
            lane.shutdown()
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


def smoke_window(app, window):
    for index in range(window.tabs.count()):
        window.tabs.setCurrentIndex(index)
        app.processEvents()
    icon = window.windowIcon().pixmap(48, 48)
    success = window.tabs.count() == 6 and window.broadcast_tabs.count() == 2 and window.isVisible() and not icon.isNull()
    window.close()
    return 0 if success else 1


if __name__ == '__main__':
    app = QApplication(sys.argv)
    window = create_panel()
    window.resize(860, 820)
    window.show()
    sys.exit(smoke_window(app, window) if '--smoke' in sys.argv else app.exec())
