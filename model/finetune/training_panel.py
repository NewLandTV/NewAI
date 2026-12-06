"""Explicitly launch and monitor one local training process."""
import json
from pathlib import Path
import sys

from PySide6.QtCore import QProcess, QProcessEnvironment, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QMessageBox, QPlainTextEdit,
                              QProgressBar, QPushButton, QSizePolicy, QSpinBox, QVBoxLayout, QWidget)

from . import dataset as data
from .training import CONTEXTS, DEFAULT_SYSTEM, EVENT, UA_SYSTEM, inspect_base
from .ui import ROOT, documents, label


class TrainingPanel(QWidget):
    busy_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.paths = {}
        self.proc = None
        self.last_error = self.loss = self.completed = None
        self.stopping = False
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 7, 0, 0)
        row.setSpacing(9)
        self.form = QWidget(objectName='section')
        left = QVBoxLayout(self.form)
        left.setContentsMargins(13, 11, 13, 11)
        left.setSpacing(4)
        row.addWidget(self.form, 59)
        left.addWidget(label('어떤 문답을 배울까요?', 'heading'))
        left.addWidget(label('내보낸 검수본으로만 학습해요. 이후에 문답을 고쳤다면 다시 내보내 주세요.', 'hint', wrap=True))
        self.labels = {}
        for key, title, hint in (
            ('bundle', '검수 데이터셋', '문답 검수에서 내보낸 폴더를 선택해 주세요.'),
            ('base', '기반 모델', '원본 Qwen 모델 폴더가 필요해요. GGUF는 사용할 수 없어요.'),
            ('out', '결과 폴더', '아직 없는 새 폴더의 이름을 정해 주세요.'),
        ):
            controls = QHBoxLayout()
            controls.addWidget(label(title), 1)
            pick = QPushButton('폴더 선택…' if key != 'out' else '새 폴더 이름…')
            pick.setAccessibleName(f'{title} 선택')
            pick.clicked.connect(lambda _checked=False, name=key: self.choose(name))
            controls.addWidget(pick)
            left.addLayout(controls)
            info = self.labels[key] = label(hint, 'choice', wrap=True)
            left.addWidget(info)
        options = QHBoxLayout()
        self.epochs = QSpinBox()
        self.epochs.setRange(1, 5)
        self.context = QComboBox()
        for tokens in CONTEXTS:
            self.context.addItem(f'{tokens:,}토큰', tokens)
        self.context.setCurrentIndex(self.context.findData(512))
        self.device = QComboBox()
        self.device.addItem('CPU', 'cpu')
        self.device.addItem('CUDA', 'cuda')
        for title, field in [('반복', self.epochs), ('문맥 길이', self.context), ('학습 장치', self.device)]:
            options.addWidget(label(title, buddy=field))
            options.addWidget(field)
        options.addStretch()
        left.addLayout(options)
        self.system = QPlainTextEdit(DEFAULT_SYSTEM)
        self.system.setTabChangesFocus(True)
        self.system.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.system.setMinimumHeight(74)
        prompt_head = QHBoxLayout()
        prompt_head.addWidget(label('캐릭터 지침', buddy=self.system), 1)
        preset = QPushButton('유아 예시 넣기')
        preset.clicked.connect(lambda: self.system.setPlainText(UA_SYSTEM))
        prompt_head.addWidget(preset)
        left.addLayout(prompt_head)
        left.addWidget(self.system, 1)
        self.start = QPushButton('로컬 학습 시작…', objectName='primary')
        self.start.clicked.connect(self.start_training)
        left.addWidget(self.start)

        progress = QWidget(objectName='section')
        right = QVBoxLayout(progress)
        right.setContentsMargins(13, 12, 13, 12)
        row.addWidget(progress, 41)
        right.addWidget(label('학습 진행', 'heading'))
        self.status = label('아직 시작하지 않았어요.', 'notice', wrap=True)
        right.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setAccessibleName('학습 진행률')
        self.bar.setValue(0)
        right.addWidget(self.bar)
        self.validation = label('검증 손실: 아직 없음', 'count', wrap=True)
        right.addWidget(self.validation)
        right.addWidget(label('학습은 답변과 종료 표식에만 적용해요. 학습에 쓰지 않은 검증 문답으로 가장 나은 결과를 골라요.',
                              'hint', wrap=True))
        right.addWidget(label('보류 자료는 이번 학습과 점수 계산에 쓰지 않아요. 완성한 결과를 기존 봇이나 방송에 자동 적용하지 않아요.',
                              'hint', wrap=True))
        right.addWidget(label('CPU에서는 오래 걸릴 수 있어요. CUDA를 선택하면 사용할 수 없을 때 멈추고 CPU로 바꾸지 않아요.',
                              'hint', wrap=True))
        right.addStretch()
        controls = QHBoxLayout()
        self.stop = QPushButton('학습 중지')
        self.stop.clicked.connect(self.cancel)
        controls.addWidget(self.stop)
        self.show_folder = QPushButton('완료 폴더 열기')
        self.show_folder.clicked.connect(self.open_result)
        controls.addWidget(self.show_folder)
        controls.addStretch()
        right.addLayout(controls)
        self.update_controls()

    @property
    def busy(self):
        return self.proc is not None

    def inform(self, message, *, error=False):
        self.status.setObjectName('error' if error else 'notice')
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(message)

    def update_controls(self):
        self.form.setEnabled(not self.busy)
        self.start.setEnabled(all(key in self.paths for key in ('bundle', 'base', 'out')))
        self.stop.setEnabled(self.busy and not self.stopping)
        self.show_folder.setEnabled(not self.busy and self.completed is not None)

    def choose(self, key):
        if key == 'out':
            name, _ = QFileDialog.getSaveFileName(self, '새 학습 결과 폴더 이름', str(documents() / 'NewAI-LoRA-결과'))
        else:
            title = '검수 데이터셋 폴더 선택' if key == 'bundle' else '기반 Qwen 모델 폴더 선택'
            name = QFileDialog.getExistingDirectory(self, title, str(documents()))
        if not name:
            return
        path = Path(name).resolve()
        try:
            if key == 'bundle':
                groups, _ = data.load_bundle(path)
                counts = {split: {'rows': len(group)} for split, group in groups.items()}
                self.set_bundle(path, counts)
            else:
                if key == 'base':
                    inspect_base(path)
                elif path.exists() or not path.parent.is_dir():
                    raise data.DatasetError('결과를 덮어쓰지 않아요. 저장할 위치에서 새 폴더 이름을 정해 주세요.')
                self.paths[key] = path
                self.labels[key].setText(path.name)
                self.labels[key].setToolTip(str(path))
        except (OSError, data.DatasetError) as error:
            self.paths.pop(key, None)
            self.labels[key].setText('올바른 폴더를 다시 선택해 주세요.')
            self.labels[key].setToolTip('')
            self.inform(str(error) if isinstance(error, data.DatasetError) else '선택한 폴더의 파일을 읽을 수 없어요.', error=True)
        else:
            self.inform('준비를 마치면 시작을 눌러 이번 학습에 쓸 자료를 확인해 주세요.')
        self.update_controls()

    def set_bundle(self, path, counts):
        if self.busy:
            return  # Keep the selected snapshot visible while its child process is running.
        self.paths['bundle'] = path
        count = '  |  '.join(f'{data.SPLIT_NAMES[split]} {counts[split]["rows"]:,}' for split in data.SPLITS)
        self.labels['bundle'].setText(f'{path.name}\n{count}')
        self.labels['bundle'].setToolTip(str(path))
        self.update_controls()

    def clear_bundle(self):
        self.paths.pop('bundle', None)
        self.labels['bundle'].setText('문답 검수에서 내보낸 폴더를 선택해 주세요.')
        self.labels['bundle'].setToolTip('')
        self.update_controls()

    def start_training(self):
        if self.busy or not all(k in self.paths for k in ('bundle', 'base', 'out')):
            return
        try:
            system = data.clean(self.system.toPlainText())
            groups, manifest = data.load_bundle(self.paths['bundle'])
            if not groups['train'] or not groups['dev']:
                raise data.DatasetError('학습과 검증에 다른 출처의 검수 문답을 각각 한 묶음 이상 준비해 주세요.')
            if self.paths['out'].exists():
                raise data.DatasetError('기존 결과를 덮어쓰지 않아요. 새 결과 폴더 이름을 지정해 주세요.')
        except (OSError, data.DatasetError) as error:
            self.inform(str(error) if isinstance(error, data.DatasetError) else '검수본 폴더를 다시 선택해 주세요.', error=True)
            return
        dialog = QMessageBox(self)
        dialog.setWindowTitle('이 컴퓨터에서 학습 시작')
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(f'{self.paths["bundle"].name}의 학습 {len(groups["train"]):,}묶음으로 시작할까요?')
        dialog.setInformativeText(f'검증 {len(groups["dev"]):,}묶음으로 결과를 고르고, 보류 {len(groups["holdout"]):,}묶음은 쓰지 않아요.\n'
                                  '문답과 모델을 외부로 보내지 않으며 기존 모델을 덮어쓰지 않아요.')
        begin = dialog.addButton('이 PC에서 시작', QMessageBox.ButtonRole.AcceptRole)
        abort = dialog.addButton('취소', QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(abort)
        dialog.exec()
        if dialog.clickedButton() != begin:
            return
        self.run(system, manifest)

    def run(self, system, manifest):
        self.last_error = self.loss = self.completed = None
        self.stopping = False
        self.lines = b''
        proc = self.proc = QProcess(self)
        proc.setWorkingDirectory(str(ROOT))
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert('PYTHONIOENCODING', 'utf-8')
        environment.insert('PYTHONUTF8', '1')
        proc.setProcessEnvironment(environment)
        args = ['-u', '-m', 'model.finetune.training', '--system-stdin',
                '--bundle', str(self.paths['bundle']), '--base', str(self.paths['base']), '--out', str(self.paths['out']),
                '--epochs', str(self.epochs.value()), '--context', str(self.context.currentData()),
                '--expect-manifest', manifest]
        if self.device.currentData() == 'cuda':
            args.append('--cuda')
        proc.readyReadStandardOutput.connect(self.read_events)
        proc.readyReadStandardError.connect(proc.readAllStandardError)  # Don't show file paths or user-provided data from libraries.
        proc.finished.connect(self.finished)
        proc.errorOccurred.connect(self.process_error)

        def send():
            proc.write(system.encode('utf-8'))
            proc.closeWriteChannel()

        proc.started.connect(send)
        self.inform('로컬 학습 도구를 여는 중이에요.')
        self.bar.setRange(0, 0)
        self.validation.setText('검증 손실: 아직 없음')
        self.update_controls()
        self.busy_changed.emit(True)
        proc.start(sys.executable, args)

    def read_events(self):
        if self.proc is None:
            return
        raw = self.lines + bytes(self.proc.readAllStandardOutput())
        *lines, self.lines = raw.split(b'\n')
        self.lines = self.lines[-8192:]
        marker = EVENT.encode('ascii')
        for line in lines:
            if not line.startswith(marker):
                continue
            try:
                event = json.loads(line[len(marker):])
                if event['event'] == 'error':
                    self.last_error = event['text']
                elif not self.stopping:
                    if event['event'] == 'phase':
                        self.inform(event['text'])
                    elif event['event'] == 'step':
                        self.bar.setRange(0, event['total'])
                        self.bar.setValue(event['step'])
                        self.inform(f'학습 중이에요. {event["step"]:,}/{event["total"]:,}단계')
                    elif event['event'] in ('validation', 'complete'):
                        self.loss = float(event['loss'])
                        self.validation.setText(f'검증 손실: {self.loss:.4f}')
            except (ValueError, KeyError, TypeError):
                continue

    def process_error(self, kind):
        if kind == QProcess.ProcessError.FailedToStart:
            self.last_error = '로컬 Python을 실행하지 못했어요. 학습용 설치를 확인해 주세요.'
            self.finished(-1, QProcess.ExitStatus.CrashExit)

    def finished(self, code, status):
        if self.proc is None:
            return
        self.read_events()
        self.proc.deleteLater()
        self.proc = None
        out = self.paths['out']
        success = (status == QProcess.ExitStatus.NormalExit and code == 0 and (out/'completed.json').is_file() and
                   (out/'best'/'adapter_model.safetensors').is_file())
        self.bar.setRange(0, 100)
        self.bar.setValue(100 if success else 0)
        if success:
            self.completed = out
            self.inform('학습을 마쳤어요. 검증 손실이 가장 낮았던 LoRA 어댑터를 저장했어요.')
        elif self.stopping:
            self.inform('학습을 중지했어요. 완료 표시가 없는 결과는 쓰지 말고 새 폴더에서 시작해 주세요.')
        else:
            self.inform(self.last_error or '학습 도구가 끝났지만 결과가 완성되지 않았어요. 메모리와 설치를 확인해 주세요.', error=True)
        self.update_controls()
        self.busy_changed.emit(False)

    def cancel(self):
        if self.proc is None:
            return
        proc = self.proc
        self.stopping = True
        self.inform('이번 학습을 중지하는 중이에요.')
        self.update_controls()
        proc.terminate()
        QTimer.singleShot(1500, lambda: proc.kill() if self.proc is proc else None)

    def open_result(self):
        if self.completed and not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.completed))):
            self.inform('결과 폴더를 열 수 없어요. 파일 탐색기에서 지정했던 폴더를 열어 주세요.', error=True)
