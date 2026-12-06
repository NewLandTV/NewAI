"""PySide intake panel. Raw video frames and OCR candidates stay in memory."""
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QThread, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QHBoxLayout, QHeaderView, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton, QVBoxLayout, QWidget)

from . import media
from .ui import documents, label, populate, table


KINDS = {'track': '트랙 자막', 'caption': '화면 자막', 'chat': '화면 채팅'}
COLORS = {'caption': '#ffbe79', 'chat': '#8fe1ec'}
DEFAULTS = {'caption': (.12, .77, .88, .97), 'chat': (.68, .12, .98, .72)}


class FrameView(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(210)
        self.setAccessibleName('영상 화면과 읽을 영역')
        self.setAccessibleDescription('그림을 드래그하거나 영역 지정 버튼에서 위치를 입력해 주세요.')
        self.kind = 'caption'
        self.image = QPixmap()
        self.regions = {}
        self.first = self.last = None

    def set_image(self, raw=None, *, reset=False):
        picture = QPixmap()
        if raw is not None and not picture.loadFromData(raw, 'PNG'):
            raise media.MediaError('미리보기 그림을 읽지 못했어요. 다른 시각을 선택해 주세요.')
        self.image = picture
        if reset:
            self.regions.clear()
            self.first = self.last = None
            self.changed.emit()
        self.update()

    def bounds(self):
        if self.image.isNull():
            return QRectF()
        size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF((self.width()-size.width()) / 2, (self.height()-size.height()) / 2, size.width(), size.height())

    def normalized(self, point):
        rect = self.bounds()
        return QPointF(max(0., min(1., (point.x()-rect.x()) / rect.width())),
                       max(0., min(1., (point.y()-rect.y()) / rect.height())))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.bounds().contains(event.position()):
            self.first = self.last = self.normalized(event.position())
            self.update()

    def mouseMoveEvent(self, event):
        if self.first is not None:
            self.last = self.normalized(event.position())
            self.update()

    def mouseReleaseEvent(self, event):
        if self.first is not None and event.button() == Qt.MouseButton.LeftButton:
            region = QRectF(self.first, self.normalized(event.position())).normalized()
            self.first = self.last = None
            if region.width() >= .02 and region.height() >= .02:
                self.set_region((region.left(), region.top(), region.right(), region.bottom()))
            self.update()

    def set_region(self, region):
        self.regions[self.kind] = region
        self.changed.emit()
        self.update()

    def clear_region(self):
        self.regions.pop(self.kind, None)
        self.changed.emit()
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#162b3b'))
        bounds = self.bounds()
        if bounds.isEmpty():
            painter.setPen(QColor('#e1ecf2'))
            painter.drawText(self.rect().adjusted(14, 0, -14, 0), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             'MP4를 열면 여기에 영상이 보여요.\n자막바와 채팅창을 각각 지정해 주세요.')
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(bounds, self.image, QRectF(self.image.rect()))
        regions = dict(self.regions)
        if self.first is not None:
            drag = QRectF(self.first, self.last).normalized()
            regions[self.kind] = (drag.left(), drag.top(), drag.right(), drag.bottom())
        for kind, (x1, y1, x2, y2) in regions.items():
            rect = QRectF(bounds.x()+x1*bounds.width(), bounds.y()+y1*bounds.height(),
                          (x2-x1)*bounds.width(), (y2-y1)*bounds.height())
            color = QColor(COLORS[kind])
            painter.setPen(QPen(color, 2 if kind == self.kind else 1))
            painter.drawRect(rect)
            width = painter.fontMetrics().horizontalAdvance(KINDS[kind]) + 12
            chip = QRectF(min(rect.left(), bounds.right()-width), max(rect.top()-22, bounds.top()), width, 22)
            painter.fillRect(chip, color)
            painter.setPen(QColor('#162b3b'))
            painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, KINDS[kind])


class Task(QThread):
    result = Signal(object)
    info = Signal(str)
    error = Signal(str)

    def __init__(self, work, parent):
        super().__init__(parent)
        self.work = work
        self.job = media.Job(self.info.emit)

    def run(self):
        try:
            value = self.work(self.job)
            self.job.check()
        except media.Cancelled:
            self.info.emit('읽기를 중지했어요. 이미 표시된 후보만 남아 있어요.')
        except media.MediaError as error:
            self.error.emit(str(error))
        except ImportError:
            self.error.emit('화면 글자 읽기 도구가 빠져 있어요. 설치 안내를 확인해 주세요.')
        except Exception:
            self.error.emit('영상이나 실행 도구를 읽지 못했어요. 파일과 설치 경로를 확인한 뒤 다시 시도해 주세요.')
        else:
            self.result.emit(value)


class VideoPanel(QWidget):
    picked = Signal(object, str)
    busy_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.video = self.task = None
        self.candidates = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 7, 0, 0)
        layout.setSpacing(9)
        file_bar = QHBoxLayout()
        open_button = QPushButton('MP4 열기…', objectName='primary')
        open_button.clicked.connect(self.choose)
        self.file_label = label('선택한 영상이 없어요.', 'hint')
        file_bar.addWidget(open_button)
        file_bar.addWidget(self.file_label, 1)
        layout.addLayout(file_bar)
        layout.addWidget(label('선택한 파일과 영역만 읽어요. 원본 영상, 프레임, 추출 후보는 작업 파일에 넣지 않아요.', 'hint', wrap=True))

        panels = QHBoxLayout()
        monitor = QWidget(objectName='section')
        work = QVBoxLayout(monitor)
        work.setContentsMargins(13, 11, 13, 12)
        preview_bar = QHBoxLayout()
        preview_bar.addWidget(label('읽을 위치', 'heading'), 1)
        self.time = self.second_input()
        preview_bar.addWidget(label('보기 시각', buddy=self.time))
        preview_bar.addWidget(self.time)
        self.seek = QPushButton('이 시각 보기')
        self.seek.clicked.connect(self.seek_frame)
        preview_bar.addWidget(self.seek)
        work.addLayout(preview_bar)
        self.frame = FrameView()
        self.frame.changed.connect(self.update_controls)
        work.addWidget(self.frame, 1)
        region_bar = QHBoxLayout()
        for kind, title in [('caption', '자막바'), ('chat', '채팅창')]:
            check = QRadioButton(title)
            check.setChecked(kind == 'caption')
            check.toggled.connect(lambda on, k=kind: self.region_kind(k) if on else None)
            region_bar.addWidget(check)
        region_bar.addStretch()
        self.coords = QPushButton('영역 지정…')
        self.coords.clicked.connect(self.set_coords)
        self.clear_region = QPushButton('영역 지우기')
        self.clear_region.clicked.connect(self.frame.clear_region)
        region_bar.addWidget(self.coords)
        region_bar.addWidget(self.clear_region)
        work.addLayout(region_bar)

        span = QHBoxLayout()
        self.start, self.end = self.second_input(), self.second_input()
        self.step = self.second_input(10)
        self.step.setMinimum(.5)
        self.step.setSingleStep(.5)
        self.step.setValue(1)
        for text, spin in [('시작', self.start), ('끝', self.end), ('간격', self.step)]:
            span.addWidget(label(text, buddy=spin))
            span.addWidget(spin)
            spin.valueChanged.connect(self.update_controls)
        span.addStretch()
        work.addLayout(span)
        reads = QHBoxLayout()
        self.tracks = QComboBox()
        self.tracks.setPlaceholderText('MP4를 열면 자막 트랙이 표시돼요.')
        self.tracks.setAccessibleName('자막 트랙')
        self.tracks.currentIndexChanged.connect(self.update_controls)
        self.read_track = QPushButton('트랙 자막 추출')
        self.read_track.clicked.connect(self.extract_track)
        reads.addWidget(self.tracks, 1)
        reads.addWidget(self.read_track)
        work.addLayout(reads)
        screen = QHBoxLayout()
        self.languages = QComboBox()
        self.languages.addItem('한국어 + 영어', 'kor+eng')
        self.languages.addItem('영어만', 'eng')
        self.languages.setAccessibleName('화면 글자 언어')
        self.read_ocr = QPushButton('화면 글자 추출', objectName='primary')
        self.read_ocr.clicked.connect(self.extract_ocr)
        screen.addWidget(self.languages, 1)
        screen.addWidget(self.read_ocr)
        work.addLayout(screen)
        self.sample_hint = label('글자 위치가 바뀌면 구간을 나눠 다시 지정해 주세요.', 'hint', wrap=True)
        work.addWidget(self.sample_hint)
        panels.addWidget(monitor, 55)

        candidates = QWidget(objectName='section')
        review = QVBoxLayout(candidates)
        review.setContentsMargins(13, 11, 13, 12)
        review.addWidget(label('아직 검수하지 않은 글', 'heading'))
        review.addWidget(label('시각은 영상 시작 기준이에요. 화면 글자의 화자·띄어쓰기는 직접 확인해 주세요.', 'hint', wrap=True))
        self.list = table(('종류', '시각', '읽은 글'))
        self.list.setAccessibleName('추출 후보 목록')
        self.list.setMinimumHeight(155)
        header = self.list.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.list.itemSelectionChanged.connect(self.select_candidate)
        self.list.cellDoubleClicked.connect(lambda *_: self.use_candidate())
        review.addWidget(self.list, 1)
        self.raw = QPlainTextEdit(readOnly=True)
        self.raw.setPlaceholderText('후보를 고르면 원문과 관찰 시각을 볼 수 있어요.')
        self.raw.setAccessibleName('선택한 후보의 원문')
        self.raw.setFixedHeight(84)
        review.addWidget(self.raw)
        actions = QHBoxLayout()
        self.clear_candidates = QPushButton('후보 비우기')
        self.clear_candidates.clicked.connect(lambda: self.reset_candidates())
        self.take = QPushButton('질문으로 가져오기', objectName='primary')
        self.take.clicked.connect(self.use_candidate)
        actions.addWidget(self.clear_candidates)
        actions.addStretch()
        actions.addWidget(self.take)
        review.addLayout(actions)
        panels.addWidget(candidates, 45)
        layout.addLayout(panels, 1)
        status = QHBoxLayout()
        self.status = label('MP4를 열거나, 문답 검수에서 직접 질문과 답을 적어 보세요.', 'notice', wrap=True)
        self.stop = QPushButton('읽기 중지')
        self.stop.clicked.connect(self.cancel)
        status.addWidget(self.status, 1)
        status.addWidget(self.stop)
        layout.addLayout(status)
        self.controls = (open_button, monitor, candidates)
        self.update_controls()

    @staticmethod
    def second_input(maximum=360_000):
        value = QDoubleSpinBox()
        value.setRange(0, maximum)
        value.setDecimals(3)
        value.setSingleStep(1)
        value.setSuffix('초')
        value.setMaximumWidth(106)
        return value

    @property
    def busy(self):
        return self.task is not None

    def inform(self, message, *, error=False):
        self.status.setObjectName('error' if error else 'notice')
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(message)

    def update_controls(self, *_):
        loaded = self.video is not None
        if hasattr(self, 'controls'):
            for control in self.controls:
                control.setEnabled(not self.busy)
        self.stop.setVisible(self.busy)
        for widget in (self.time, self.seek, self.start, self.end, self.step, self.languages, self.coords, self.tracks):
            widget.setEnabled(loaded)
        self.clear_region.setEnabled(loaded and self.frame.kind in self.frame.regions)
        start, end, step = self.span()
        valid = loaded and start < end
        self.read_track.setEnabled(bool(valid and self.tracks.currentData() is not None))
        self.read_ocr.setEnabled(bool(valid and self.frame.regions))
        if loaded:
            count = len(range(start, end, step))
            n = len(self.frame.regions)
            self.sample_hint.setText(f'지정 영역 {n}/2 · 화면 {count}장 (한 번에 최대 {media.MAX_FRAMES}장)')
        else:
            self.sample_hint.setText('짧은 구간부터 읽어 보세요. 영역이 움직이면 구간을 나눠 주세요.')
        self.clear_candidates.setEnabled(bool(self.candidates))
        self.take.setEnabled(0 <= self.list.currentRow() < len(self.candidates))

    def span(self):
        return tuple(round(item.value() * 1000) for item in (self.start, self.end, self.step))

    def region_kind(self, kind):
        self.frame.kind = kind
        self.frame.update()
        self.update_controls()

    def set_coords(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(f'{KINDS[self.frame.kind]} 영역 지정')
        form = QFormLayout(dialog)
        top = label('영상의 왼쪽 위를 기준으로 백분율을 입력해 주세요.', wrap=True)
        form.addRow(top)
        coords = []
        x, y, right, bottom = self.frame.regions.get(self.frame.kind, DEFAULTS[self.frame.kind])
        for title, value in zip(('왼쪽', '위쪽', '너비', '높이'), (x, y, right-x, bottom-y)):
            field = QDoubleSpinBox()
            field.setRange(0, 100)
            field.setDecimals(1)
            field.setSuffix('%')
            field.setValue(value*100)
            form.addRow(label(title, buddy=field), field)
            coords.append(field)
        buttons = QDialogButtonBox()
        buttons.addButton('영역 적용', QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton('취소', QDialogButtonBox.ButtonRole.RejectRole)
        form.addRow(buttons)
        buttons.rejected.connect(dialog.reject)

        def apply():
            x, y, w, h = [f.value()/100 for f in coords]
            if min(w, h) < .02 or max(x+w, y+h) > 1.000001:
                top.setText('너비와 높이는 2% 이상, 영역 전체는 영상 안으로 맞춰 주세요.')
                return
            self.frame.set_region((x, y, min(1., x+w), min(1., y+h)))
            dialog.accept()

        buttons.accepted.connect(apply)
        dialog.exec()

    def launch(self, work, ready, message):
        if self.busy:
            return
        self.inform(message)
        task = self.task = Task(work, self)
        task.result.connect(ready)
        task.info.connect(self.inform)
        task.error.connect(lambda message: self.inform(message, error=True))
        task.finished.connect(self.finished)
        self.update_controls()
        self.busy_changed.emit(True)
        task.start()

    def finished(self):
        self.task.deleteLater()
        self.task = None
        self.update_controls()
        self.busy_changed.emit(False)

    def cancel(self):
        if self.busy:
            self.task.job.stopped.set()
            self.inform('읽기를 중지하는 중이에요.')

    def choose(self):
        name, _ = QFileDialog.getOpenFileName(self, '로컬 MP4 열기', str(documents()), 'MP4 영상 (*.mp4 *.MP4)')
        if not name:
            return
        answer = QMessageBox.question(self, '자료 사용 허락', '이 영상에서 자막과 채팅을 읽어도 된다는 허락을 확인했나요?\n'
                                      '영상을 바꾸면 현재 추출 후보는 비워져요.',
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            def load(job):
                video = media.open_video(job, Path(name))
                return video, media.preview(job, video, 0)

            self.launch(load, self.loaded, '파일을 읽는 중이에요.')

    def loaded(self, result):
        video, raw = result
        try:
            self.frame.set_image(raw, reset=True)
        except media.MediaError as error:
            self.inform(str(error), error=True)
            return
        self.video = video
        name = video.path.name
        if len(name) > 46:
            name = name[:30] + '…' + name[-14:]
        self.file_label.setText(f'{name}  |  {media.timestamp(video.duration_ms)}')
        self.time.setRange(0, (video.duration_ms-1)/1000)
        self.time.setValue(0)
        for widget in (self.start, self.end):
            widget.setRange(0, video.duration_ms/1000)
        self.start.setValue(0)
        self.end.setValue(min(30, video.duration_ms/1000))
        self.tracks.clear()
        for track in video.tracks:
            if track.codec in media.TEXT_CODECS:
                self.tracks.addItem(f'트랙 {track.index} · {track.language or "언어 미표시"}', track)
        if not self.tracks.count():
            self.tracks.addItem('읽을 수 있는 자막 트랙 없음')
        self.tracks.setCurrentIndex(0)
        self.reset_candidates(False)
        self.inform('트랙 자막을 바로 읽거나, 화면에서 자막바와 채팅창을 각각 드래그해 주세요.')

    def seek_frame(self):
        video, at = self.video, round(self.time.value()*1000)

        def apply(raw):
            try:
                self.frame.set_image(raw)
            except media.MediaError as error:
                self.inform(str(error), error=True)
            else:
                self.inform('지정한 영역은 유지돼요. 필요하면 새 위치로 옮겨 주세요.')

        self.launch(lambda job: media.preview(job, video, at), apply, '선택한 시각의 화면을 여는 중이에요.')

    def extract_track(self):
        video, track = self.video, self.tracks.currentData()
        start, end, _ = self.span()
        self.launch(lambda job: media.subtitles(job, video, track, start, end), self.add_candidates,
                    '선택한 트랙의 자막을 읽는 중이에요.')

    def extract_ocr(self):
        video, regions, language = self.video, dict(self.frame.regions), self.languages.currentData()
        start, end, step = self.span()
        self.launch(lambda job: media.ocr(job, video, regions, start, end, step, language), self.add_candidates,
                    '지정한 영역에서 글자를 찾는 중이에요.')

    def add_candidates(self, new):
        merged = {}
        for row in (*self.candidates, *new):
            k = (row.kind, row.start_ms, row.text)
            if k not in merged or merged[k].end_ms < row.end_ms:
                merged[k] = row
        if len(merged) > media.MAX_CANDIDATES:
            self.inform('후보를 먼저 검수하거나 비워 주세요. 한 영상에서 최대 600개를 화면에 둘 수 있어요.', error=True)
            return
        self.candidates = sorted(merged.values(), key=lambda row: (row.start_ms, row.kind))
        self.refresh_list()
        if new:
            self.inform(f'이번 읽기에서 {len(new)}개를 찾았어요. 원문을 확인한 뒤 질문으로 가져오세요.')
        else:
            self.inform('이 구간에서는 글자를 찾지 못했어요. 시각이나 영역, 읽기 언어를 바꿔 보세요.')

    def reset_candidates(self, notify=True):
        self.candidates = []
        self.refresh_list()
        if notify:
            self.inform('미검수 후보를 비웠어요. 검수한 문답과 질문에 가져온 글은 그대로예요.')

    def clear_video(self):
        self.video = None
        self.frame.set_image(reset=True)
        self.tracks.clear()
        self.file_label.setText('선택한 영상이 없어요.')
        for widget in (self.time, self.start, self.end):
            widget.setValue(0)
        self.reset_candidates(False)
        self.inform('MP4를 열거나, 문답 검수에서 직접 질문과 답을 적어 보세요.')

    def refresh_list(self):
        self.list.clearSelection()
        self.list.setCurrentCell(-1, -1)
        populate(self.list, [(KINDS[row.kind], media.timestamp(row.start_ms), ' '.join(row.text.split()))
                             for row in self.candidates])
        self.select_candidate()

    def select_candidate(self):
        i = self.list.currentRow()
        if 0 <= i < len(self.candidates):
            row = self.candidates[i]
            self.raw.setPlainText(f'{media.timestamp(row.start_ms)} ~ {media.timestamp(row.end_ms)}\n{row.text}')
        else:
            self.raw.clear()
        self.update_controls()

    def use_candidate(self):
        i = self.list.currentRow()
        if self.video and not self.busy and 0 <= i < len(self.candidates):
            self.picked.emit(self.candidates[i], self.video.origin)
