"""Editable drafts and an explicit boundary to the persisted, reviewed dialogue set."""
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLineEdit, QMessageBox,
                              QPlainTextEdit, QPushButton, QSizePolicy, QTabWidget, QVBoxLayout, QWidget)

from . import dataset as data
from .media import timestamp
from .ui import documents, label, populate, table
from .video_panel import KINDS


class Pair(QWidget):
    def __init__(self, question, reply):
        super().__init__()
        self.question = QPlainTextEdit()
        self.reply = QPlainTextEdit()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 5, 0, 0)
        for title, editor, text, hint in (
            ('질문', self.question, question, '예: 작은 공방 지붕에 어울리는 재료는 무엇인가요?'),
            ('답변', self.reply, reply, '캐릭터가 말할 답을 직접 적어 주세요.'),
        ):
            v.addWidget(label(title, buddy=editor))
            editor.setTabChangesFocus(True)
            editor.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
            editor.setMinimumHeight(73)
            editor.setPlaceholderText(hint)
            editor.setPlainText(text)
            v.addWidget(editor, 1)


class ReviewPanel(QWidget):
    changed = Signal()
    exported = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.rows = ()
        self.origin = self.editing = None
        self.draft_changed = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 7, 0, 0)
        layout.setSpacing(9)
        left = QWidget(objectName='section')
        form = QVBoxLayout(left)
        form.setContentsMargins(13, 11, 13, 12)
        layout.addWidget(left, 54)
        top = QHBoxLayout()
        top.addWidget(label('질문과 답 검수하기', 'heading'), 1)
        fresh = QPushButton('새 문답')
        fresh.clicked.connect(self.new_draft)
        top.addWidget(fresh)
        form.addLayout(top)
        self.draft_source = label('직접 입력', 'notice', wrap=True)
        form.addWidget(self.draft_source)
        self.pairs = QTabWidget()
        self.pairs.setAccessibleName('문답 차례')
        form.addWidget(self.pairs, 1)
        pair_actions = QHBoxLayout()
        self.append_button = QPushButton('다음 문답 추가')
        self.drop_button = QPushButton('이 차례 지우기')
        self.append_button.clicked.connect(lambda: self.add_pair())
        self.drop_button.clicked.connect(self.drop_pair)
        pair_actions.addWidget(self.append_button)
        pair_actions.addWidget(self.drop_button)
        pair_actions.addStretch()
        form.addLayout(pair_actions)
        self.group = QLineEdit()
        self.group.setMaxLength(120)
        self.group.setPlaceholderText('예: 가상 공방 리허설 1회')
        self.group.textChanged.connect(self.touch)
        self.split = QComboBox()
        for split in data.SPLITS:
            self.split.addItem(data.SPLIT_NAMES[split], split)
        self.split.currentIndexChanged.connect(self.touch)
        group_bar = QHBoxLayout()
        group_bar.addWidget(label('출처 묶음', buddy=self.group))
        group_bar.addWidget(self.group, 1)
        group_bar.addWidget(label('구분', buddy=self.split))
        group_bar.addWidget(self.split)
        form.addLayout(group_bar)
        self.group_hint = label('', 'hint', wrap=True)
        form.addWidget(self.group_hint)
        self.approve = QCheckBox('학습 허락과 화자를 확인했고, 개인정보를 뺐어요.')
        form.addWidget(self.approve)
        self.commit = QPushButton('검수한 문답 추가', objectName='primary')
        self.commit.clicked.connect(self.commit_draft)
        form.addWidget(self.commit)

        right = QWidget(objectName='section')
        kept = QVBoxLayout(right)
        kept.setContentsMargins(13, 11, 13, 12)
        layout.addWidget(right, 46)
        kept.addWidget(label('검수한 문답', 'heading'))
        self.count = label('', 'count')
        kept.addWidget(self.count)
        self.saved = table(('구분', '문답', '첫 질문'))
        self.saved.setAccessibleName('검수한 문답 목록')
        self.saved.setColumnWidth(0, 92)
        self.saved.setColumnWidth(1, 55)
        self.saved.itemSelectionChanged.connect(self.selection)
        self.saved.cellDoubleClicked.connect(lambda *_: self.edit_selected())
        self.saved.setMinimumHeight(145)
        kept.addWidget(self.saved, 1)
        row_actions = QHBoxLayout()
        self.edit = QPushButton('문답 수정')
        self.move = QPushButton('묶음 구분 변경…')
        self.remove = QPushButton('문답 삭제…')
        self.edit.clicked.connect(self.edit_selected)
        self.move.clicked.connect(self.move_selected)
        self.remove.clicked.connect(self.remove_selected)
        for button in (self.edit, self.move, self.remove):
            row_actions.addWidget(button)
        row_actions.addStretch()
        kept.addLayout(row_actions)
        kept.addWidget(label('같은 방송·영상 조각·다시 쓴 질문은 같은 묶음에 두세요. 같은 질문은 다른 구분에 넣을 수 없어요.',
                             'hint', wrap=True))
        self.compat = QCheckBox('N1용 단일 문답도 따로 내보내기')
        self.compat.setToolTip('학습 분할 안의 한 번짜리 문답만 다른 형식으로 내보내요. 두 형식을 같이 학습하지 마세요.')
        kept.addWidget(self.compat)
        self.export_button = QPushButton('검수 데이터셋 내보내기…', objectName='primary')
        self.export_button.clicked.connect(self.export)
        kept.addWidget(self.export_button)
        self.status = label('영상 후보를 가져오거나 왼쪽에 직접 문답을 적어 보세요.', 'notice', wrap=True)
        kept.addWidget(self.status)
        self.reset_draft()
        self.refresh()

    def inform(self, text, error=False):
        self.status.setObjectName('error' if error else 'notice')
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(text)

    def touch(self, *_):
        self.draft_changed = True
        self.approve.setChecked(False)

    def can_replace(self):
        return not self.draft_changed or QMessageBox.question(
            self, '아직 검수하지 않은 문답', '편집 중인 문답을 버릴까요? 오른쪽에 추가한 문답은 그대로예요.',
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Discard

    def new_draft(self):
        if self.can_replace():
            self.reset_draft()

    def reset_draft(self, *, candidate=None, origin=None, editing=None):
        self.origin, self.editing = origin, editing
        while self.pairs.count():
            widget = self.pairs.widget(0)
            self.pairs.removeTab(0)
            widget.deleteLater()
        self.group.clear()
        self.group.setEnabled(editing is None)
        self.split.setEnabled(editing is None)
        previous = editing or next((r for r in self.rows if r.origin == origin), None)
        self.split.setCurrentIndex(self.split.findData(previous.split) if previous else 0)
        self.commit.setText('문답 수정 저장' if editing else '검수한 문답 추가')
        if editing:
            self.draft_source.setText(f'검수한 문답 수정 중 · {data.SPLIT_NAMES[editing.split]}')
            self.group_hint.setText('출처는 유지돼요. 여러 문답의 구분은 목록에서 묶음 단위로 바꿀 수 있어요.')
            for q, a in editing.pairs:
                self.add_pair(q, a, dirty=False)
        elif candidate:
            self.draft_source.setText(f'영상에서 가져옴 · {KINDS[candidate.kind]} · {timestamp(candidate.start_ms)}')
            self.group_hint.setText('비우면 이 MP4만 묶어요. 같은 방송의 다른 파일·직접 입력과 묶으려면 동일한 이름을 적어요.')
            self.add_pair(candidate.text, dirty=False)
        else:
            self.draft_source.setText('직접 입력')
            self.group_hint.setText('같은 방송이나 이어지는 대화에 같은 묶음 이름을 써 주세요. 이름 자체는 저장하지 않아요.')
            self.add_pair(dirty=False)
        self.pairs.setCurrentIndex(0)
        self.approve.setChecked(False)
        self.draft_changed = candidate is not None
        self.update_pair_buttons()

    def from_candidate(self, candidate, origin):
        pair = self.pairs.currentWidget()
        if not self.editing and self.origin == origin and not pair.question.toPlainText().strip():
            pair.question.setPlainText(candidate.text)
        else:
            if not self.can_replace():
                return False
            self.reset_draft(candidate=candidate, origin=origin)
        self.inform('후보 글을 질문에 가져왔어요. 닉네임·화자 표시를 지우고, 답은 직접 적어 주세요.')
        return True

    def add_pair(self, question='', answer='', *, dirty=True):
        if self.pairs.count() >= data.MAX_PAIRS:
            return
        widget = Pair(question, answer)
        widget.question.textChanged.connect(self.touch)
        widget.reply.textChanged.connect(self.touch)
        i = self.pairs.addTab(widget, f'{self.pairs.count()+1}번째')
        self.pairs.setCurrentIndex(i)
        if dirty:
            self.touch()
            widget.question.setFocus()
        self.update_pair_buttons()

    def drop_pair(self):
        if self.pairs.count() <= 1:
            return
        i = self.pairs.currentIndex()
        widget = self.pairs.widget(i)
        self.pairs.removeTab(i)
        widget.deleteLater()
        self.touch()
        self.update_pair_buttons()

    def update_pair_buttons(self):
        for i in range(self.pairs.count()):
            self.pairs.setTabText(i, f'{i+1}번째')
        self.append_button.setEnabled(self.pairs.count() < data.MAX_PAIRS)
        self.drop_button.setEnabled(self.pairs.count() > 1)

    def contents(self):
        for i in range(self.pairs.count()):
            pair = self.pairs.widget(i)
            yield pair.question.toPlainText(), pair.reply.toPlainText()

    def commit_draft(self):
        if not self.approve.isChecked():
            self.inform('학습 허락, 화자, 개인정보를 확인한 뒤 왼쪽에 표시해 주세요.', error=True)
            self.approve.setFocus()
            return
        split = self.split.currentData()
        name = self.group.text()
        if self.editing:
            origin, group = self.editing.origin, self.editing.group
        else:
            try:
                origin = self.origin or data.source_key('m', name)
                old = next((r for r in self.rows if r.origin == origin), None)
                group = data.source_key('s', name) if name.strip() else (old.group if old else origin)
            except data.DatasetError as error:
                self.inform(str(error), error=True)
                self.group.setFocus()
                return
        try:
            pairs = []
            for i, (q, a) in enumerate(self.contents()):
                try:
                    pairs.append((data.clean(q), data.clean(a)))
                except data.DatasetError as error:
                    self.pairs.setCurrentIndex(i)
                    raise data.DatasetError(f'{i+1}번째 문답: {error}') from error
            row = data.reviewed(origin, group, split, pairs, row_id=self.editing.id if self.editing else None)
            if self.editing:
                updated = tuple(row if item.id == row.id else item for item in self.rows)
            else:
                updated = (*self.rows, row)
            self.rows = data.checked(updated)
        except data.DatasetError as error:
            self.inform(str(error), error=True)
            return
        self.reset_draft()
        self.refresh(row.id)
        self.changed.emit()
        self.inform('검수한 문답을 목록에 반영했어요. 나중에 이어 쓰려면 위에서 작업 저장을 눌러 주세요.')

    def selected(self):
        i = self.saved.currentRow()
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def selection(self):
        for button in (self.edit, self.move, self.remove):
            button.setEnabled(self.selected() is not None)

    def edit_selected(self):
        if (row := self.selected()) and self.can_replace():
            self.reset_draft(editing=row)

    def move_selected(self):
        if not (row := self.selected()):
            return
        if self.editing and self.editing.group == row.group:
            self.inform('수정 중인 문답을 먼저 반영하거나 새 문답을 눌러 주세요.', error=True)
            return
        count = sum(item.group == row.group for item in self.rows)
        names = list(data.SPLIT_NAMES.values())
        name, ok = QInputDialog.getItem(self, '출처 묶음 구분 변경', f'같은 묶음의 문답 {count}개를 어디로 옮길까요?',
                                        names, data.SPLITS.index(row.split), False)
        if ok and name != data.SPLIT_NAMES[row.split]:
            new = data.SPLITS[names.index(name)]
            try:
                self.rows = data.checked(tuple(replace(item, split=new) if item.group == row.group else item for item in self.rows))
            except data.DatasetError as error:
                self.inform(str(error), error=True)
                return
            self.refresh(row.id)
            self.changed.emit()
            self.inform(f'같은 묶음의 {count}개를 {name}으로 옮겼어요. 이전 내보내기 파일은 바뀌지 않아요.')

    def remove_selected(self):
        if not (row := self.selected()):
            return
        answer = QMessageBox.question(self, '검수 문답 삭제', '선택한 문답 한 묶음을 작업에서 지울까요?\n'
                                      '이미 내보낸 자료와 학습 결과는 바뀌지 않아요.',
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            if self.editing and self.editing.id == row.id:
                self.reset_draft()
            self.rows = tuple(item for item in self.rows if item.id != row.id)
            self.refresh()
            self.changed.emit()
            self.inform('목록에서 문답을 지웠어요. 작업에 반영하려면 작업 저장을 눌러 주세요.')

    def refresh(self, selected_id=None):
        self.saved.clearSelection()
        self.saved.setCurrentCell(-1, -1)
        populate(self.saved, [(data.SPLIT_NAMES[r.split], f'{len(r.pairs)}쌍', ' '.join(r.pairs[0][0].split())) for r in self.rows])
        for index, row in enumerate(self.rows):
            if row.id == selected_id:
                self.saved.selectRow(index)
                break
        self.selection()
        self.count.setText('   |   '.join(f'{data.SPLIT_NAMES[split]} {sum(r.split == split for r in self.rows):,}' for split in data.SPLITS))
        self.export_button.setEnabled(bool(self.rows))

    def load(self, rows):
        self.rows = rows
        self.reset_draft()
        self.refresh()
        self.inform(f'검수한 문답 {len(rows):,}묶음이 있어요.' if rows else '왼쪽에 질문과 답을 적어 새 문답을 추가해 보세요.')

    def export(self):
        folder, _ = QFileDialog.getSaveFileName(self, '새 데이터셋 폴더 이름 지정', str(documents() / 'NewAI-검수-데이터셋'))
        if not folder:
            return
        try:
            counts = data.export_bundle(Path(folder), self.rows, n1=self.compat.isChecked())
        except FileExistsError:
            self.inform('기존 폴더는 덮어쓰지 않아요. 새 이름을 선택해 주세요.', error=True)
        except OSError:
            self.inform('저장할 수 없는 위치예요. 내 컴퓨터의 다른 폴더를 선택해 주세요.', error=True)
        except data.DatasetError as error:
            self.inform(str(error), error=True)
        else:
            self.exported.emit(Path(folder), counts)
            self.inform('검수한 문답만 구분별로 내보냈어요. 로컬 학습에서 이 데이터셋을 바로 고를 수 있어요.')
