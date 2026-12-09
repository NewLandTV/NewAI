"""Explicitly launch and monitor one local training process."""
import json
from pathlib import Path
import sys
from threading import Event

from PySide6.QtCore import QProcess, QProcessEnvironment, QThread, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QMessageBox, QPlainTextEdit,
                              QProgressBar, QPushButton, QSizePolicy, QSpinBox, QVBoxLayout, QWidget)

from . import checkpoints, models
from . import dataset as data
from .training import CONTEXTS, DEFAULT_SYSTEM, EVENT, UA_SYSTEM, inspect_base
from .ui import ROOT, documents, label


class ModelDownload(QThread):
    ready = Signal(object)
    failed = Signal(str)
    progress = Signal(int)

    def __init__(self, preset, cache, *, reuse_only, parent):
        super().__init__(parent)
        self.preset, self.cache, self.reuse_only = preset, cache, reuse_only
        self.stopped = Event()

    def run(self):
        try:
            path = models.install(self.preset, self.cache, stopped=self.stopped, reuse_only=self.reuse_only,
                                  progress=lambda received, size: self.progress.emit(received * 100 // size))
        except models.InstallCancelled:
            return
        except Exception as error:
            self.failed.emit(models.install_error(error))
        else:
            self.ready.emit(path)


class TrainingPanel(QWidget):
    busy_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.paths = {}
        self.proc = self.download = None
        self.cache = models.default_cache()
        self.last_error = self.loss = self.completed = None
        self.resume_path = self.last_checkpoint = self.holdout_text = None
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
            ('base', '기반 모델', '아직 고르지 않았어요. 원본을 설치하거나 받은 폴더를 선택해 주세요.'),
            ('out', '결과 폴더', '아직 없는 새 폴더의 이름을 정해 주세요.'),
        ):
            controls = QHBoxLayout()
            controls.addWidget(label(title), 1)
            pick = QPushButton({'base': '내 폴더 선택…', 'out': '새 폴더 이름…'}.get(key, '폴더 선택…'))
            pick.setAccessibleName(f'{title} 선택')
            pick.clicked.connect(lambda _checked=False, name=key: self.choose(name))
            controls.addWidget(pick)
            left.addLayout(controls)
            if key == 'base':
                choices = QHBoxLayout()
                self.model_choices = QComboBox()
                self.model_choices.setAccessibleName('설치할 기반 모델')
                for option in models.PRESETS.values():
                    self.model_choices.addItem(option.label, option.id)
                self.get_model = QPushButton('원본 설치…')
                self.get_model.clicked.connect(self.install_model)
                choices.addWidget(self.model_choices, 1)
                choices.addWidget(self.get_model)
                left.addLayout(choices)
                self.model_hint = label('', 'hint', wrap=True)
                left.addWidget(self.model_hint)
                self.model_choices.currentIndexChanged.connect(self.update_model_choice)
                self.update_model_choice()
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
        right.addWidget(label('작업 상태', 'heading'))
        self.status = label('아직 시작하지 않았어요.', 'notice', wrap=True)
        right.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setAccessibleName('설치 또는 학습 진행률')
        self.bar.setValue(0)
        right.addWidget(self.bar)
        controls = QHBoxLayout()
        self.stop = QPushButton('학습 중지')
        self.stop.clicked.connect(self.cancel)
        controls.addWidget(self.stop)
        self.show_folder = QPushButton('결과 폴더 열기')
        self.show_folder.clicked.connect(self.open_result)
        controls.addWidget(self.show_folder)
        controls.addStretch()
        right.addLayout(controls)
        self.validation = label('검증 손실: 아직 없음', 'count', wrap=True)
        right.addWidget(self.validation)
        right.addWidget(label('검증 문답으로 가장 나은 어댑터를 골라요. 기존 봇과 방송의 모델은 바뀌지 않아요.',
                               'hint', wrap=True))
        self.records = QWidget()
        artifacts = QVBoxLayout(self.records)
        artifacts.setContentsMargins(0, 6, 0, 0)
        artifacts.setSpacing(4)
        artifacts.addWidget(label('남길 기록', 'heading'))
        self.keep_checkpoints = QCheckBox('중간 체크포인트 저장')
        artifacts.addWidget(self.keep_checkpoints)
        artifacts.addWidget(label(f'{checkpoints.INTERVAL}단계마다, 그리고 각 반복이 끝날 때 저장해요. 다른 PC에서 이어 할 수 있어요.',
                                  'hint', wrap=True))
        self.save_report = QCheckBox('검증·보류 평가 요약 저장')
        artifacts.addWidget(self.save_report)
        artifacts.addWidget(label('보류 문답은 결과를 고른 뒤에만 채점해요. 요약에는 점수만 남기고 문답은 넣지 않아요.',
                                  'hint', wrap=True))
        right.addWidget(self.records)
        right.addWidget(label('CPU는 오래 걸릴 수 있어요. CUDA가 없으면 CPU로 자동 전환하지 않아요.',
                               'hint', wrap=True))
        right.addStretch()
        self.update_controls()

    @property
    def busy(self):
        return self.proc is not None or self.download is not None

    def inform(self, message, *, error=False):
        self.status.setObjectName('error' if error else 'notice')
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(message)

    def update_controls(self):
        self.form.setEnabled(not self.busy)
        self.records.setEnabled(not self.busy)
        self.start.setEnabled(all(key in self.paths for key in ('bundle', 'base', 'out')))
        self.stop.setText('설치 중지' if self.download is not None else '학습 중지')
        self.stop.setEnabled(self.busy and not self.stopping)
        self.show_folder.setEnabled(not self.busy and (self.completed is not None or self.resume_path is not None))

    def update_model_choice(self, *_):
        option = models.PRESETS[self.model_choices.currentData()]
        cached = option.folder(self.cache).is_dir()
        self.get_model.setText('설치본 선택' if cached else '원본 설치…')
        self.model_hint.setText(f'{option.size / 1e9:.2f}GB · {option.license} · GGUF 대신 이 원본으로 학습해요.')

    def install_model(self):
        if self.busy:
            return
        preset = models.PRESETS[self.model_choices.currentData()]
        cached = preset.folder(self.cache).is_dir()
        if not cached:
            dialog = QMessageBox(self)
            dialog.setWindowTitle('내 컴퓨터에 원본 설치')
            dialog.setText(f'{preset.label} 원본을 내려받을까요?')
            dialog.setInformativeText(f'Hugging Face에서 약 {preset.size / 1e9:.2f}GB를 받아요. '
                                      f'라이선스는 {preset.license}이에요. 문답과 영상은 보내지 않아요.')
            accept = dialog.addButton('모델 받기', QMessageBox.ButtonRole.AcceptRole)
            abort = dialog.addButton('취소', QMessageBox.ButtonRole.RejectRole)
            dialog.setDefaultButton(abort)
            dialog.exec()
            if dialog.clickedButton() != accept:
                return
        self.stopping = False
        self.bar.setRange(0, 0)
        self.inform('설치된 원본을 확인하는 중이에요.' if cached else '원본 모델을 받는 중이에요. 문답은 전송하지 않아요.')
        worker = self.download = ModelDownload(preset, self.cache, reuse_only=cached, parent=self)
        worker.ready.connect(self.model_ready)
        worker.failed.connect(self.model_failed)
        worker.progress.connect(self.model_progress)
        worker.finished.connect(self.model_finished)
        self.update_controls()
        self.busy_changed.emit(True)
        worker.start()

    def model_progress(self, percent):
        if not self.stopping:
            self.bar.setRange(0, 100)
            self.bar.setValue(percent)

    def model_ready(self, path):
        if self.stopping:
            return
        try:
            self.set_base(path)
        except (data.DatasetError, OSError) as error:
            self.model_failed(models.install_error(error))
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(100)
            self.inform('원본을 확인하고 이번 학습에 선택했어요. 설치 후에는 인터넷 없이 학습해요.')

    def model_failed(self, text):
        if not self.stopping:
            self.bar.setRange(0, 100)
            self.bar.setValue(0)
            self.inform(text, error=True)

    def model_finished(self):
        self.download.deleteLater()
        self.download = None
        if self.stopping:
            self.bar.setRange(0, 100)
            self.bar.setValue(0)
            self.inform('모델 설치를 중지했어요. 기존 모델은 그대로예요.')
        self.update_model_choice()
        self.update_controls()
        self.busy_changed.emit(False)

    def set_base(self, path):
        config, _ = inspect_base(path)
        limit = config.get('max_position_embeddings', config.get('n_positions'))
        if type(limit) is not int or limit < min(CONTEXTS):
            raise data.DatasetError('이 모델에서 사용할 수 있는 문맥 길이를 확인하지 못했어요.')
        for index in range(self.context.count()):
            self.context.model().item(index).setEnabled(self.context.itemData(index) <= limit)
        if self.context.currentData() > limit:
            self.context.setCurrentIndex(self.context.findData(max(size for size in CONTEXTS if size <= limit)))
        self.paths['base'] = path
        name = {'qwen2': 'Qwen2 계열', 'qwen3': 'Qwen3', 'gpt2': 'GPT-2'}[config['model_type']]
        self.labels['base'].setText(f'{name} 원본 · {path.name}')
        self.labels['base'].setToolTip(str(path))

    def choose(self, key):
        if key == 'out':
            name, _ = QFileDialog.getSaveFileName(self, '새 학습 결과 폴더 이름', str(documents() / 'NewAI-LoRA-결과'))
        else:
            title = '검수 데이터셋 폴더 선택' if key == 'bundle' else '학습용 원본 모델 폴더 선택'
            name = QFileDialog.getExistingDirectory(self, title, str(documents()))
        if not name:
            return
        path = Path(name).resolve()
        try:
            if key == 'bundle':
                groups, _ = data.load_bundle(path)
                counts = {split: {'rows': len(group)} for split, group in groups.items()}
                self.set_bundle(path, counts)
            elif key == 'base':
                self.set_base(path)
            else:
                if path.exists() or not path.parent.is_dir():
                    raise data.DatasetError('결과를 덮어쓰지 않아요. 저장할 위치에서 새 폴더 이름을 정해 주세요.')
                self.paths[key] = path
                self.labels[key].setText(path.name)
                self.labels[key].setToolTip(str(path))
        except (OSError, data.DatasetError) as error:
            if key != 'base' or key not in self.paths:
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
        holdout = (f'최종 선택 뒤 보류 {len(groups["holdout"]):,}묶음을 평가해 요약해요.' if self.save_report.isChecked()
                   and groups['holdout'] else '보류 문답은 채점하지 않아요.')
        saved = '\n중간 체크포인트를 내 컴퓨터에 남겨요.' if self.keep_checkpoints.isChecked() else ''
        dialog.setInformativeText(f'검증 {len(groups["dev"]):,}묶음으로 결과를 골라요.\n{holdout}{saved}\n'
                                  '문답과 모델을 외부로 보내지 않고 기존 모델도 덮어쓰지 않아요.')
        begin = dialog.addButton('이 PC에서 시작', QMessageBox.ButtonRole.AcceptRole)
        abort = dialog.addButton('취소', QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(abort)
        dialog.exec()
        if dialog.clickedButton() != begin:
            return
        self.run(system, manifest)

    def run(self, system, manifest):
        self.last_error = self.loss = self.completed = None
        self.resume_path = self.last_checkpoint = self.holdout_text = None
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
        if self.keep_checkpoints.isChecked():
            args.append('--save-checkpoints')
        if self.save_report.isChecked():
            args.append('--save-report')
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
                elif event['event'] == 'checkpoint':
                    self.last_checkpoint = event['step']
                    self.resume_path = self.paths['out']
                elif not self.stopping:
                    if event['event'] == 'phase':
                        self.inform(event['text'])
                    elif event['event'] == 'step':
                        self.bar.setRange(0, event['total'])
                        self.bar.setValue(event['step'])
                        self.inform(f'학습 중이에요. {event["step"]:,}/{event["total"]:,}단계')
                    elif event['event'] == 'holdout':
                        self.holdout_text = (f'보류 손실: {float(event["loss"]):.4f}' if 'loss' in event else event['text'])
                    elif event['event'] in ('validation', 'complete'):
                        self.loss = float(event['loss'])
                        self.validation.setText(f'검증 손실: {self.loss:.4f}' + (f'\n{self.holdout_text}' if self.holdout_text else ''))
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
            extra = ' 평가 요약도 저장했어요.' if (out / 'evaluation-summary.json').is_file() else ''
            self.inform('학습을 마쳤어요. 검증 손실이 가장 낮았던 LoRA 어댑터를 저장했어요.' + extra)
        elif self.stopping:
            if self.last_checkpoint:
                self.inform(f'학습을 중지했어요. {self.last_checkpoint:,}단계를 저장했어요. 사용 안내의 “다른 컴퓨터에서 이어 하기”를 참고해 주세요.')
            else:
                self.inform('학습을 중지했어요. 재개할 상태가 저장되지 않았다면 새 폴더에서 시작해 주세요.')
        else:
            self.inform(self.last_error or '학습 도구가 끝났지만 결과가 완성되지 않았어요. 메모리와 설치를 확인해 주세요.', error=True)
        self.update_controls()
        self.busy_changed.emit(False)

    def cancel(self):
        if self.download is not None:
            self.stopping = True
            self.download.stopped.set()
            self.inform('받기를 중지하는 중이에요.')
            self.update_controls()
            return
        if self.proc is None:
            return
        proc = self.proc
        self.stopping = True
        self.inform('이번 학습을 중지하는 중이에요.')
        self.update_controls()
        proc.terminate()
        QTimer.singleShot(1500, lambda: proc.kill() if self.proc is proc else None)

    def open_result(self):
        folder = self.completed or self.resume_path
        if folder and not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            self.inform('결과 폴더를 열 수 없어요. 파일 탐색기에서 지정했던 폴더를 열어 주세요.', error=True)
