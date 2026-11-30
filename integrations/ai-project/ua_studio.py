"""Standalone NewAI panel for current Ai-project versions without a plugin loader."""
import os
from pathlib import Path
import json
import re
import shutil
import signal
import subprocess
import sys

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea,
                               QTabWidget, QVBoxLayout, QWidget)

from install import install
from ua_broadcast import AUTO_MESSAGES
from ua_setup import (HERE, ROOT, PRESETS, SECRETS, available_node, credential, discord_invite, prepare_steps,
                      read_config, runtime_env, runtime_python, write_config)
from ua_vts import MESSAGES as VTS_MESSAGES


STYLE = '''
QWidget { color: #202c35; background: #edf0f1; font-size: 14px; }
QLabel#title { font-size: 29px; font-weight: bold; }
QLabel#ribbon { color: #99322d; font-weight: bold; }
QLabel#status { background: #dce5e9; padding: 10px; border-left: 3px solid #526b79; }
QTabBar::tab { padding: 10px 20px; background: #dce5e9; color: #293743; border-bottom: 2px solid #b5c3cb; }
QTabBar::tab:selected { background: #edf0f1; border-bottom: 3px solid #99322d; }
QPushButton, QComboBox, QLineEdit { background: #fbfcfc; padding: 7px 11px; border: 1px solid #8b9da8; border-radius: 4px; }
QPushButton:hover { background: #dce5e9; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus { border: 2px solid #356587; }
QCheckBox:focus, QTabBar:focus { background: #dce5e9; }
QPushButton:disabled { color: #5f6a70; background: #dce1e3; }
QPushButton#primary { color: white; background: #324d5b; font-weight: bold; }
QPushButton#primary:focus { border: 2px solid #99322d; }
QPushButton#primary:disabled { background: #52636b; }
'''
IDLE_CHOICES = {'normal': {'label': '보통'}, 'soft': {'label': '잔잔하게'}, 'off': {'label': '끔 · 립싱크만'}}
AUTO_LINES = {f'[자동 출력] {text}': code for code, text in AUTO_MESSAGES.items()}
MOTION_LINES = {f'[움직임] {text}': code for code, text in VTS_MESSAGES.items()}
DISCORD_STATUS = json.loads((ROOT / 'discord-status.json').read_text(encoding='utf-8'))
VERSION = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))['version']


class StudioPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'NewAI 작업대 · v{VERSION}')
        self.setStyleSheet(STYLE)
        self.config = read_config()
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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(9)
        layout.addWidget(self.label(f'NewAI v{VERSION}  /  사전 테스트판', 'ribbon'))
        layout.addWidget(self.label('NewAI 작업대', 'title'))
        layout.addWidget(self.label('로컬 모델로 디스코드에서 대화하고, 필요할 때 방송 출력을 연결하세요.'))
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.status = self.label('처음 실행한다면 모델 탭에서 사용할 언어 모델을 준비해 주세요.', 'status')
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
        self.discord_tab()
        self.model_tab()
        self.output_tab()
        self.apps_tab()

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
        layout, form, footer = self.tab('2. 모델', '유아와 대화할 로컬 모델을 골라요. 설치가 중단되면 같은 버튼으로 다시 시도하세요.')
        self.row(form, 'preset', '유아 언어 모델', choices=PRESETS)
        self.row(form, 'debug', '개발 진단 기록 켜기')
        form.addRow('게임 행동 모델', self.label('미연결 · 이 테스트판에는 포함되지 않아요.'))
        layout.addWidget(self.label('OBS 음성이나 디스코드 음성도 쓸 거라면 해당 탭에서 먼저 켠 뒤 준비해 주세요.'))
        self.button(layout, '유아 시험 답변 보기', lambda: self.check('model'))
        self.button(layout, 'Node.js 설치 안내 열기', lambda: QDesktopServices.openUrl(QUrl('https://nodejs.org/en/download')))
        layout.addStretch()
        self.button(footer, '선택한 모델과 연결 도구 준비', self.prepare, primary=True)

    def output_tab(self):
        layout, form, footer = self.tab('3. 방송 출력', '음성을 켜면 말하는 속도에 맞춰 자막이 나타나요. 음성을 끄면 승인된 답을 한 번에 표시해요.')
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
        layout, form, footer = self.tab('1. 디스코드', '봇은 시작 명령을 보낸 사람의 말만 들어요. 녹음은 남기지 않고, 답변은 채널에 있는 사람이 함께 들어요.')
        self.row(form, 'secret_discord', '디스코드 봇 토큰', secret=True)
        self.row(form, 'discord_voice', '음성 채널 대화 사용')
        layout.addWidget(self.label('처음 실행하거나 음성을 켰다면 모델 탭에서 준비해 주세요. 봇이 준비된 뒤 음성 채널에 들어가 봇을 멘션하고 ‘음성 시작’을 보내세요.'))
        self.button(layout, '로컬 텍스트 시험', lambda: self.check_discord('text'))
        self.button(layout, '로컬 음성 인식·합성 시험', lambda: self.check_discord('voice'))
        self.button(layout, '디스코드 개발자 포털 열기', lambda: QDesktopServices.openUrl(QUrl('https://discord.com/developers/applications')))
        self.button(layout, '봇 토큰 확인 후 서버 초대 열기', lambda: self.check('discord'))
        self.button(layout, '디스코드 봇 토큰 보관', lambda: self.keep('discord'))
        self.button(layout, '보관한 디스코드 봇 토큰 지우기', lambda: self.forget('discord'))
        layout.addStretch()
        self.button(footer, '유아 디스코드 봇 시작', self.launch_discord, primary=True)

    def apps_tab(self):
        layout, form, _ = self.tab('4. 선택 연동', 'Ai-project는 별도로 사용하는 경우에만 연결하세요. 디스코드와 방송 출력에는 필요하지 않아요.')
        self.row(form, 'ai_project', 'Ai-project 폴더')
        self.button(layout, 'Ai-project 폴더 선택', self.choose)
        self.button(layout, 'Ai-project에 선택 모듈 추가', self.install_module)
        layout.addStretch()

    def values(self):
        values = {}
        for key in self.config:
            widget = self.entries[key]
            values[key] = (widget.isChecked() if isinstance(widget, QCheckBox) else widget.currentData()
                           if isinstance(widget, QComboBox) else widget.text().strip())
        return values

    def save(self):
        config = self.values()
        write_config(config)
        return config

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
            install(Path(folder), versioned=True)
        except FileExistsError:
            raise RuntimeError('같은 이름의 다른 모듈이 이미 있어요. 기존 파일은 덮어쓰지 않았어요.') from None
        self.status.setText('유아 dev 모듈을 추가했어요. Ai-project의 기존 파일과 설정은 그대로예요.')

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
        self.progress.setVisible(value)
        self.stop.setVisible(value)

    def prepare(self):
        config = self.save()
        if self.relay and self.relay.poll() is None:
            raise RuntimeError('먼저 열려 있는 방송 리허설을 중지해 주세요.')
        key = (config['preset'], config['voice'], config['discord_voice'])
        if key != self.resume_key or not runtime_python().is_file():
            self.finished_steps.clear()
        self.resume_key = key
        self.sequence = iter(prepare_steps(config))
        self.sequence_env = self.environ(config)
        self.next_step()

    def next_step(self):
        try:
            stage, command = next(step for step in self.sequence if step[0] not in self.finished_steps)
        except StopIteration:
            self.sequence = None
            self.finished_steps.clear()
            self.status.setText('준비했어요. 디스코드 탭에서 로컬 시험을 하거나 봇을 시작해 보세요.')
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            self.sequence = None
            raise RuntimeError(str(error) if isinstance(error, RuntimeError) else '설치 도구를 열지 못했어요.') from None
        else:
            self.start(stage, command, self.sequence_env)

    def checked_python(self):
        python = runtime_python()
        if not python.is_file():
            raise RuntimeError('먼저 모델 탭에서 실행 도구를 준비해 주세요.')
        return str(python)

    def check(self, kind):
        config = self.save()
        env = self.environ(config, kind)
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
        env = self.environ(config, 'discord')
        env['NEWAI_STUDIO'] = '1'
        self.start('디스코드 봇 시작 중…', [available_node(), str(ROOT / 'index.js')], env, live='discord')
        self.stop.setText('디스코드 봇 중지')

    def check_discord(self, kind):
        config = self.save()
        self.checked_python()
        env = self.environ(config)
        env['NEWAI_STUDIO'] = '1'
        self.start('디스코드용 로컬 도구 시험 중…', [available_node(), str(ROOT / 'index.js'), f'--check-{kind}'],
                   env, live='discord-check')

    def launch_relay(self, *, automatic=False):
        if self.relay and self.relay.poll() is None:
            raise RuntimeError('리허설 창이 이미 열려 있어요. 그 창에서 Ctrl+C를 누르면 중지할 수 있어요.')
        config = self.save()
        flags = [f'--{key}' for key in ('obs', 'voice', 'vts') if config[key]]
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
            self.start('자동 출력 준비 중 · 아직 내보내지 않아요.', [*args, '--auto'], env, live='auto')
            self.stop.setText('자동 출력 중지')
            return
        options = {'creationflags': subprocess.CREATE_NEW_CONSOLE} if os.name == 'nt' else {}
        if os.name != 'nt':
            if not (terminal := shutil.which('x-terminal-emulator')):
                raise RuntimeError('이 시스템에서는 동봉 안내의 콘솔 실행 방법을 사용해 주세요.')
            args = [terminal, '-e', *args]
        self.relay = subprocess.Popen(args, cwd=ROOT, env=env, **options)
        self.status.setText('리허설 창을 열었어요. 공개할 답을 검토한 뒤 ‘공개’를 입력하세요. Ctrl+C로 중지해요.')

    def start(self, stage, command, env, callback=None, *, live=None):
        process = QProcess(self)
        if os.name == 'nt':
            command = [sys.executable, str(HERE / 'ua_windows_job.py'), *command]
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
        try:
            self.save()
        except OSError:
            pass
        self.stop_task()
        if self.process:
            self.process.waitForFinished(1200)
        super().closeEvent(event)


def create_panel(parent=None):
    """Optional entry point for a future Ai Studio settings-page loader."""
    return StudioPanel(parent)


if __name__ == '__main__':
    app = QApplication(sys.argv)
    window = create_panel()
    window.resize(660, 760)
    window.show()
    if '--smoke' in sys.argv:
        for index in range(window.tabs.count()):
            window.tabs.setCurrentIndex(index)
            app.processEvents()
        sys.exit(0 if window.tabs.count() == 4 and window.isVisible() else 1)
    sys.exit(app.exec())
