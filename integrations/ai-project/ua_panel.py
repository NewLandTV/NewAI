"""Small Qt building blocks shared by the connection editor and scene workbench."""
from threading import Event, Thread

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QFormLayout, QLabel, QPushButton


def label(text, role=''):
    widget = QLabel(text)
    widget.setObjectName(role)
    widget.setWordWrap(True)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def form_layout():
    form = QFormLayout()
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    return form


def button(layout, text, action, *, primary=False):
    widget = QPushButton(text)
    if primary:
        widget.setObjectName('primary')
    widget.clicked.connect(action)
    layout.addWidget(widget)
    return widget


class Job(QObject):
    """The Qt thread owns the UI, while blocking loopback I/O runs in a cancellable worker."""
    delivery = Signal(str, object)

    def __init__(self, parent):
        super().__init__(parent)
        self.delivery.connect(self.delivered)
        self.cancel = None
        self.callbacks = None

    @property
    def busy(self):
        return self.cancel is not None

    def start(self, work, done, *, progress=None):
        if self.busy:
            raise RuntimeError('이전 작업이 끝난 뒤 다시 시도해 주세요.')
        self.cancel = cancel = Event()
        self.callbacks = done, progress

        def emit(kind, value):
            try:
                self.delivery.emit(kind, value)
            except RuntimeError:  # The window was closed while the worker was unwinding.
                pass

        def run():
            try:
                result = work(cancel, lambda: emit('start', None))
            except InterruptedError:
                emit('stopped', None)
            except RuntimeError as error:
                emit('failed', error)
            except (OSError, ValueError, KeyError, TypeError):
                emit('failed', RuntimeError('요청을 마치지 못했어요. 실행 도구와 연결을 확인해 주세요.'))
            else:
                emit('done', result)

        Thread(target=run, daemon=True).start()

    def delivered(self, kind, value):
        if self.callbacks is None:
            return
        done, progress = self.callbacks
        if kind == 'start':
            if progress and not self.cancel.is_set():
                progress()
            return
        stopped = self.cancel.is_set()
        self.callbacks = self.cancel = None
        done('stopped', None) if stopped else done(kind, value)

    def stop(self):
        if self.cancel is not None:
            self.cancel.set()
