"""NewAI's standalone local fine-tuning desktop workbench."""
import argparse
from pathlib import Path
import sys

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QMainWindow, QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget

from . import dataset as data
from .review import ReviewPanel
from .training_panel import TrainingPanel
from .ui import ROOT, STYLE, documents, label, scroll
from .video_panel import VideoPanel


SUFFIX = '.newai-finetune.json'
PROJECT_FILTER = f'NewAI 문답 작업 (*{SUFFIX})'


class Studio(QMainWindow):
    def __init__(self):
        super().__init__()
        self.path = None
        self.unsaved = False
        self.resize(1160, 810)
        self.setMinimumSize(870, 590)
        self.setWindowIcon(QIcon(str(ROOT / 'NewAI.ico')))
        widget = QWidget(objectName='shell')
        self.setCentralWidget(widget)
        self.setStyleSheet(STYLE)
        column = QVBoxLayout(widget)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        header = QWidget(objectName='header')
        top = QHBoxLayout(header)
        top.setContentsMargins(19, 11, 19, 12)
        titles = QVBoxLayout()
        titles.setSpacing(3)
        titles.addWidget(label('NewAI 파인튜닝 작업대', 'title'))
        titles.addWidget(label('영상에서 읽고, 직접 검수하고, 이 컴퓨터에서 학습해요.', 'subtitle', wrap=True))
        top.addLayout(titles, 1)
        top.addWidget(label('로컬 전용', 'local'), 0, Qt.AlignmentFlag.AlignVCenter)
        column.addWidget(header)

        work = QWidget()
        body = QVBoxLayout(work)
        body.setContentsMargins(15, 9, 15, 10)
        body.setSpacing(8)
        toolbar = QHBoxLayout()
        self.project_label = label('', 'hint')
        toolbar.addWidget(self.project_label, 1)
        self.new_btn = QPushButton('새 작업')
        self.open_btn = QPushButton('작업 열기…')
        self.save_btn = QPushButton('작업 저장', objectName='primary')
        for button in (self.new_btn, self.open_btn, self.save_btn):
            toolbar.addWidget(button)
        self.new_btn.clicked.connect(self.new_project)
        self.open_btn.clicked.connect(self.open_project)
        self.save_btn.clicked.connect(self.save_project)
        self.save_key = QShortcut(QKeySequence.StandardKey.Save, self)
        self.save_key.activated.connect(self.save_project)
        body.addLayout(toolbar)

        self.tabs = QTabWidget()
        self.video, self.review, self.training = VideoPanel(), ReviewPanel(), TrainingPanel()
        for widget, title in ((self.video, '1  영상 읽기'), (self.review, '2  문답 검수'), (self.training, '3  로컬 학습')):
            self.tabs.addTab(scroll(widget), title)
        body.addWidget(self.tabs, 1)
        column.addWidget(work, 1)
        self.footer = label('방송·Discord·Ai-project에 연결하지 않는 별도 프로그램이에요.', 'hint', wrap=True)
        body.addWidget(self.footer)
        self.video.picked.connect(self.from_video)
        self.review.changed.connect(self.mark_dirty)
        self.review.exported.connect(self.training.set_bundle)
        self.video.busy_changed.connect(self.update_project)
        self.training.busy_changed.connect(self.update_project)
        self.update_project()

    @property
    def busy(self):
        return self.video.busy or self.training.busy

    def from_video(self, candidate, origin):
        if self.review.from_candidate(candidate, origin):
            self.tabs.setCurrentIndex(1)
            self.review.pairs.currentWidget().question.setFocus()

    def mark_dirty(self):
        self.unsaved = True
        self.update_project()

    def update_project(self, *_):
        name = self.path.name.removesuffix(SUFFIX) if self.path else '새 작업'
        short = name if len(name) <= 36 else name[:35] + '…'
        status = '저장하지 않은 변경' if self.unsaved else ('저장됨' if self.path else '아직 저장하지 않음')
        self.setWindowTitle('NewAI | 파인튜닝 작업대' + (' *' if self.unsaved else ''))
        self.project_label.setText(f'{short}  |  {status}')
        self.new_btn.setEnabled(not self.busy)
        self.open_btn.setEnabled(not self.busy)
        self.save_btn.setEnabled(bool(self.review.rows or (self.path and self.unsaved)))

    def save_project(self):
        if not (self.review.rows or (self.path and self.unsaved)):
            return False
        path = self.path
        if path is None:
            name, _ = QFileDialog.getSaveFileName(self, '검수한 문답 작업 저장', str(documents() / ('NewAI-문답' + SUFFIX)), PROJECT_FILTER)
            if not name:
                return False
            if not name.endswith(SUFFIX):
                name += SUFFIX
            path = Path(name)
            if path.exists():
                choice = QMessageBox.question(self, '기존 문답 작업 교체', '이 이름의 문답 작업이 이미 있어요. 현재 검수 문답으로 교체할까요?',
                                              QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                              QMessageBox.StandardButton.Cancel)
                if choice != QMessageBox.StandardButton.Yes:
                    return False
        try:
            data.save_project(path, self.review.rows)
        except (OSError, data.DatasetError):
            QMessageBox.warning(self, '저장하지 못했어요', '검수한 문답을 저장할 수 있는 위치를 선택해 주세요. 작업 파일은 16MB까지 저장해요.')
            return False
        self.path, self.unsaved = path, False
        self.update_project()
        self.footer.setText('검수한 문답만 작업 파일에 저장했어요. 미검수 글과 영상은 저장하지 않았어요.')
        return True

    def can_leave(self):
        if self.busy:
            QMessageBox.information(self, '작업이 진행 중이에요', '영상 읽기 또는 학습을 완료하거나 각 화면에서 중지한 뒤 다시 시도해 주세요.')
            return False
        if not self.review.can_replace():
            return False
        if not self.unsaved:
            return True
        choice = QMessageBox.question(self, '아직 저장하지 않은 검수 문답', '검수한 문답 변경을 작업 파일에 저장할까요?',
                                      QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                                      QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save)
        return choice == QMessageBox.StandardButton.Discard or (choice == QMessageBox.StandardButton.Save and self.save_project())

    def reset_project(self, path, rows):
        self.video.clear_video()
        self.training.clear_bundle()
        self.review.load(rows)
        self.path, self.unsaved = path, False
        self.update_project()
        self.tabs.setCurrentIndex(1)
        self.footer.setText('작업 파일에는 검수한 문답만 있어요. 영상 후보와 학습 연결은 다시 선택해 주세요.')

    def new_project(self):
        if self.can_leave():
            self.reset_project(None, ())

    def open_project(self):
        name, _ = QFileDialog.getOpenFileName(self, '검수한 문답 작업 열기', str(documents()), PROJECT_FILTER)
        if not name:
            return
        path = Path(name)
        try:
            rows = data.load_project(path)
        except (OSError, data.DatasetError):
            QMessageBox.warning(self, '작업 파일을 열지 못했어요', '작업대에서 저장한 문답 파일이 맞는지 확인해 주세요. 현재 문답은 그대로예요.')
            return
        if self.can_leave():
            self.reset_project(path, rows)

    def closeEvent(self, event):
        if self.can_leave():
            event.accept()
        else:
            event.ignore()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--smoke', action='store_true', help='Open and close the standalone window for a launch check.')
    args = parser.parse_args()
    app = QApplication([sys.argv[0]])
    app.setApplicationName('NewAI 파인튜닝 작업대')
    font = QFont()
    font.setFamilies(['Pretendard', 'Malgun Gothic', 'Apple SD Gothic Neo', 'Noto Sans CJK KR', 'Noto Sans KR', 'sans-serif'])
    app.setFont(font)
    studio = Studio()
    studio.show()
    if args.smoke:
        QTimer.singleShot(100, studio.close)
    return app.exec()
