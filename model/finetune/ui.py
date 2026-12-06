from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtWidgets import QAbstractItemView, QFrame, QLabel, QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem


ROOT = Path(__file__).resolve().parents[2]


def documents():
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or Path.home())


def label(text='', name='', *, wrap=False, buddy=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    if buddy is not None:
        widget.setBuddy(buddy)
        buddy.setAccessibleName(text)
    return widget


def scroll(contents):
    widget = QScrollArea()
    widget.setWidgetResizable(True)
    widget.setFrameShape(QFrame.Shape.NoFrame)
    widget.setWidget(contents)
    return widget


def table(headers):
    widget = QTableWidget(0, len(headers))
    widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
    widget.setHorizontalHeaderLabels(headers)
    widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setAlternatingRowColors(True)
    widget.setWordWrap(False)
    widget.verticalHeader().hide()
    widget.verticalHeader().setDefaultSectionSize(32)
    widget.horizontalHeader().setStretchLastSection(True)
    return widget


def populate(widget, rows):
    widget.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, text in enumerate(row):
            widget.setItem(i, j, QTableWidgetItem(text))


STYLE = '''
QWidget { font-size: 14px; color: #172c3e; }
QWidget#shell, QScrollArea, QDialog { background: #edf2f5; }
QWidget#header { background: #183247; }
QLabel#title { color: #ffffff; font-size: 24px; font-weight: 700; }
QLabel#subtitle { color: #d7e5ee; }
QLabel#local { color: #e5f2f3; background: #254658; border: 1px solid #61828d; border-radius: 4px; padding: 6px 10px; }
QWidget#section { background: #ffffff; border: 1px solid #d2dce3; border-radius: 7px; }
QLabel#heading { font-size: 17px; font-weight: 700; }
QLabel#hint { color: #465d6b; }
QLabel#notice { color: #183e57; background: #e6eff4; border-left: 3px solid #568198; padding: 7px 9px; }
QLabel#choice { color: #183e57; background: #e6eff4; border-left: 3px solid #568198; padding: 4px 9px; }
QLabel#error { color: #843426; background: #faeee9; padding: 7px 9px; }
QLabel#count { color: #214054; background: #f0f5f8; border-radius: 4px; font-weight: 650; padding: 5px 8px; }
QPushButton, QToolButton { background: #ffffff; color: #234256; border: 1px solid #a4b7c4; border-radius: 4px; padding: 5px 10px; min-height: 19px; }
QPushButton:hover, QToolButton:hover { background: #edf5f8; }
QPushButton:focus, QToolButton:focus { border: 2px solid #2b7792; padding: 4px 9px; }
QPushButton#primary { background: #23536b; border-color: #23536b; color: #ffffff; font-weight: 650; }
QPushButton#primary:hover { background: #17445d; }
QPushButton#primary:focus { border-color: #74b6c9; }
QPushButton:disabled, QPushButton#primary:disabled { color: #526772; background: #e7edf0; border: 1px solid #d4dfe5; padding: 5px 10px; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTableView { background: #fcfdfe; color: #172c3e; border: 1px solid #a9bdc9; border-radius: 4px; selection-background-color: #d1e5ee; selection-color: #172c3e; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { min-height: 26px; padding-left: 6px; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus, QTableView:focus { border-color: #207797; }
QHeaderView::section { background: #e8f0f4; color: #284659; border: 0; border-right: 1px solid #d7e3ea; padding: 5px 7px; font-weight: 650; }
QTableView { alternate-background-color: #f3f7f9; gridline-color: #e3eaee; }
QTabWidget::pane { border: 0; }
QTabBar::tab { background: #e6edf2; color: #334e61; border: 1px solid #c2d1db; border-bottom: 3px solid #c2d1db; padding: 8px 16px; margin-right: 4px; border-top-left-radius: 5px; border-top-right-radius: 5px; }
QTabBar::tab:selected { background: #ffffff; color: #133f56; border-bottom: 3px solid #316b83; font-weight: 700; }
QTabBar::tab:focus, QRadioButton:focus, QCheckBox:focus { outline: 1px solid #207797; }
'''
