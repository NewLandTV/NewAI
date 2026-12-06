"""Exercise the desktop UI with fictional provider replies and no real microphone or speaker."""
import base64
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'integrations/ai-project'))

from PySide6.QtCore import QObject, QRect, QTimer, Signal
from PySide6.QtWidgets import QApplication

from ua_config import ConfigFile
from ua_model_panel import TEST_QUESTION
from ua_scene import EXAMPLE, EXAMPLE_QUESTION, save_scene
from ua_scene_panel import SignalBoard
from ua_studio import create_panel
from ua_studio_smoke import wait_for
from workbench_client import WorkbenchError


FAKE_KEY = 'synthetic-model-key-for-ui-test'
FAKE_SPEECH = '마이크에서 인식한 시험 문장'
PCM = bytes(6400)


def shown_inside(widget, area):
    origin = area.mapFromGlobal(widget.mapToGlobal(widget.rect().topLeft()))
    return widget.isVisible() and area.rect().contains(QRect(origin, widget.size()))


class Device:
    def __init__(self, name):
        self.name = name

    def id(self):
        return self.name.encode()

    def description(self):
        return self.name


class AudioFixture(QObject):
    devices_changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.inputs, self.outputs = [Device('이 PC의 시험 마이크')], [Device('이 PC의 시험 스피커')]
        self.captures = self.plays = 0
        self.running = None

    def devices(self, capture):
        return self.inputs if capture else self.outputs

    def require_device(self, device, capture):
        if device not in self.devices(capture):
            raise RuntimeError('이 컴퓨터의 장치를 다시 골라 주세요.')

    def deliver(self, pcm, done):
        token = self.running = object()
        QTimer.singleShot(80, lambda: done(pcm, None) if self.running is token else None)

    def capture(self, device, done):
        self.require_device(device, True)
        self.captures += 1
        self.deliver(PCM, done)

    def play(self, device, pcm, done):
        self.require_device(device, False)
        assert pcm == PCM
        self.plays += 1
        self.deliver(True, done)

    def stop(self):
        self.running = None

    close = stop


class Backend:
    def __init__(self):
        self.calls = []
        self.dispatch, self.release = Event(), Event()
        self.dispatch.set()
        self.release.set()
        self.failure = None

    def client(self):
        return lambda cancel: self

    def request(self, operation, *, cancel, started, **fields):
        self.calls.append((operation, fields))
        for event in (self.dispatch, self.release):
            while not event.wait(.02):
                if cancel.is_set():
                    raise InterruptedError()
            if cancel.is_set():
                raise InterruptedError()
            if event is self.dispatch:
                started()
        if self.failure:
            raise WorkbenchError(self.failure)
        if operation == 'answer':
            text = '공방에서는 작은 지붕을 조립하고 있습니다.' if fields.get('scene') else '정해진 가상 상황이 없습니다.'
            return {'text': '안녕하세요. 연결 시험에 성공했습니다.' if fields['prompt'] == TEST_QUESTION else text, 'generated': True}
        return {'catalog': {'ids': ['fixture-quick', 'fixture-chat']},
                'stt': FAKE_SPEECH, 'tts': base64.b64encode(PCM).decode()}[operation]


def signal_clock_check():
    # An instant fixture can start and finish within a single Windows clock tick.
    with patch('ua_scene_panel.perf_counter', return_value=20.0) as clock:
        board = SignalBoard()
        board.begin('text', {'model', 'display'})
        board.mark('model', 'waiting')
        clock.return_value += .125
        board.mark('model', 'processing')
        clock.return_value += .125
        board.render()
        assert board.cells['model'][2].text() == '250 ms'
        clock.return_value += .25
        board.mark('model', 'done')
        assert board.turn['model'] == ('done', None, .5)
        assert board.cells['model'][2].text() == '500 ms'
        board.mark('display', 'processing')
        board.mark('display', 'done')
        assert board.cells['display'][2].text() == '< 1 ms' and not board.timer.isActive()


def audio_clock_check(app):
    """The actual Qt device runner releases the microphone while the GUI is blocked."""
    from ua_scene_audio import MIC_SECONDS, SceneAudio

    class Stream(QObject):
        readyRead = Signal()

        def __init__(self, parent):
            super().__init__(parent)
            self.remaining = PCM

        def bytesAvailable(self):
            return len(self.remaining)

        def read(self, n):
            chunk, self.remaining = self.remaining[:n], self.remaining[n:]
            return chunk

    from PySide6.QtMultimedia import QAudio
    started, released, times = Event(), Event(), []

    class Unit(QObject):
        stateChanged = Signal(object)

        def __init__(self, device, fmt, parent):
            super().__init__(parent)

        def start(self):
            times.append(monotonic())
            started.set()
            return Stream(self)

        def error(self):
            return QAudio.Error.NoError

        def stop(self):
            times.append(monotonic())
            released.set()

    class DeviceFormat:
        def isFormatSupported(self, fmt):
            return True

    audio = SceneAudio(app)
    output = []
    with patch('ua_scene_audio.QAudioSource', Unit), patch.object(audio, 'require_device'):
        try:
            audio.capture(DeviceFormat(), lambda pcm, error: output.append((pcm, error)))
            assert started.wait(3)
            # No QApplication events until after the independent worker has released the source.
            assert released.wait(MIC_SECONDS + .5)
            assert MIC_SECONDS - .15 <= times[1] - times[0] <= MIC_SECONDS + .5
            assert wait_for(app, lambda: bool(output)) and output == [(PCM, None)]
        finally:
            audio.close()


def main():
    app = QApplication([])
    signal_clock_check()
    backend = Backend()
    screen = os.environ.get('NEWAI_SMD_SCREEN')
    with TemporaryDirectory() as directory:
        profile = Path(directory) / 'workbench.json'
        window = create_panel(settings=ConfigFile(profile, None), audio_factory=AudioFixture)
        window.resize(720, 830)
        window.show()
        try:
            panel, scene = window.model_panel, window.scene
            window.tabs.setCurrentWidget(window.agent_tabs)
            window.agent_tabs.setCurrentIndex(1)
            with patch.object(window, 'scene_client', side_effect=backend.client):
                panel.picker.setCurrentIndex(panel.picker.findData('new:'))
                panel.kind.setCurrentIndex(panel.kind.findData('gemini'))
                panel.name.setText('제미나이 시험')
                panel.key.setText(FAKE_KEY)
                panel.save_button.click()
                assert window.config['providers']['gemini'].get('allow_remote') is None
                assert FAKE_KEY not in profile.read_text(encoding='utf-8')
                panel.probe.click()
                assert not backend.calls and '외부 전송' in window.status.text()
                panel.edit_button.click()
                panel.remote.setChecked(True)
                panel.save_button.click()
                panel.probe.click()
                assert wait_for(app, lambda: '모델 2개' in panel.connection_result.text())
                _, fields = backend.calls[-1]
                assert 'prompt' not in fields and fields['model_key'] == FAKE_KEY
                panel.test_model.model.setCurrentText('fixture-chat')
                panel.try_answer.click()
                assert wait_for(app, lambda: '답을 받았어요' in panel.answer_result.text())
                assert '모델 2개' in panel.connection_result.text()
                if screen:
                    assert window.grab().save(screen + '-connections.png')

                def file_label(text):
                    data = json.loads(profile.read_text(encoding='utf-8'))
                    data['providers']['gemini']['label'] = text
                    profile.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')

                file_label('편집기에서 수정')
                assert wait_for(app, lambda: panel.name.text() == '편집기에서 수정')
                panel.edit_button.click()
                panel.name.setText('화면 수정')
                file_label('그 사이에 파일 수정')
                assert wait_for(app, lambda: panel.use_file.isVisible())
                assert not panel.save_button.isEnabled()
                panel.keep_screen.click()
                assert '그 사이에 파일 수정' in profile.read_text(encoding='utf-8')
                panel.save_button.click()
                assert '화면 수정' in profile.read_text(encoding='utf-8')
                panel.edit_button.click()
                panel.name.setText('버릴 화면 수정')
                file_label('파일에서 적용')
                assert wait_for(app, lambda: panel.use_file.isVisible())
                panel.use_file.click()
                assert panel.name.text() == '파일에서 적용'

                panel.edit_button.click()
                panel.key.setText('unsaved-key-fixture')
                file_label('키 입력 중 파일 갱신')
                assert wait_for(app, lambda: panel.use_file.isVisible())
                assert panel.key.text() and 'unsaved-key-fixture' not in profile.read_text(encoding='utf-8')
                panel.use_file.click()
                assert not panel.key.text() and panel.name.text() == '키 입력 중 파일 갱신'
                file_label('파일에서 적용')
                assert wait_for(app, lambda: panel.name.text() == '파일에서 적용')

                original = profile.read_bytes()
                profile.write_bytes(b'{"providers":')
                assert wait_for(app, lambda: bool(window.settings.issue))
                assert panel.name.text() == '파일에서 적용' and profile.read_bytes() == b'{"providers":'
                assert not panel.save_button.isEnabled()
                profile.write_bytes(original)
                assert wait_for(app, lambda: not window.settings.issue)

                window.tabs.setCurrentIndex(4)
                assert window.tabs.tabText(4) == 'SMD 장면'
                path = Path(directory) / 'workshop.smd'
                fixture = {**EXAMPLE, 'routing': {'microphone': True, 'speaker': True},
                           'model': {'provider': 'gemini', 'id': 'fixture-chat'}}
                save_scene(path, fixture)
                before_open = len(backend.calls)
                scene.load_file(path)
                assert scene.draft() == fixture and scene.mic.currentData() is None and scene.speaker.currentData() is None
                assert len(backend.calls) == before_open and scene.audio.captures == scene.audio.plays == 0
                assert profile.read_bytes() == original
                scene.route_button.click()
                scene.question.setText('비공개 시험 질문')
                backend.dispatch.clear()
                backend.release.clear()
                scene.send.click()
                assert wait_for(app, lambda: len(backend.calls) > before_open)
                assert scene.board.turn['model'][0] == 'waiting' and scene.board.turn['stt'][0] == 'off'
                assert shown_inside(scene.stop_button, window) and not scene.send.isVisible()
                backend.dispatch.set()
                assert wait_for(app, lambda: scene.board.turn['model'][0] == 'processing')
                # External edits are reflected in the UI but not in the already-started request.
                file_label('진행 중 파일 변경')
                assert wait_for(app, lambda: '진행 중 파일 변경' in scene.route_summary.text())
                _, captured = backend.calls[-1]
                assert captured['connection']['label'] == '파일에서 적용'
                scene.stop_button.click()
                assert wait_for(app, lambda: not scene.busy)
                assert scene.board.turn['model'][0] == 'stopped' and scene.board.turn['display'][0] == 'skipped'
                assert not scene.answer and scene.audio.plays == 0
                backend.release.set()
                backend.failure = 'PROVIDER_CONNECT'
                scene.retry_button.click()
                assert wait_for(app, lambda: not scene.busy)
                assert scene.board.turn['model'][0] == 'failed' and 'Gemini API에 연결하지 못했어요' in scene.status.text()
                backend.failure = None
                scene.retry_button.click()
                assert wait_for(app, lambda: bool(scene.answer))
                assert scene.board.turn['display'][0] == 'done' and scene.audio.plays == 0
                assert scene.board.turn['model'][0] == 'done' and scene.board.turn['speaker'][0] == 'off'
                assert backend.calls[-1][1]['scene'] == EXAMPLE['virtual']['description']
                assert backend.calls[-1][1]['prompt'] == '비공개 시험 질문'
                assert wait_for(app, lambda: shown_inside(scene.output, scene.scroll.viewport()))
                if screen:
                    assert window.grab().save(screen + '-scene.png')

                window.resize(520, 690)
                scene.scroll.verticalScrollBar().setValue(0)
                app.processEvents()
                assert shown_inside(scene.question, window) and shown_inside(scene.send, window)
                scene.virtual.setChecked(False)
                scene.question.clear()
                scene.send.click()
                assert wait_for(app, lambda: bool(scene.answer) and shown_inside(scene.output, scene.scroll.viewport()))
                assert scene.board.turn['context'][0] == 'off'
                assert backend.calls[-1][1]['scene'] == '' and backend.calls[-1][1]['prompt'] == EXAMPLE_QUESTION
                assert shown_inside(scene.read, scene.scroll.viewport()) and shown_inside(scene.send, window)
                if screen:
                    assert window.grab().save(screen + '-compact.png')
                scene.virtual.setChecked(True)

                scene.listen.click()  # Missing local selection fails; it does not acquire a device.
                assert scene.board.turn['input'][0] == 'failed' and scene.audio.captures == 0
                scene.mic.setCurrentIndex(1)
                scene.speaker.setCurrentIndex(1)
                scene.retry_button.click()
                assert wait_for(app, lambda: bool(scene.answer))
                assert scene.board.turn['stt'][0] == 'done' and scene.audio.captures == 1
                assert backend.calls[-1][1]['prompt'] == FAKE_SPEECH and 'pcm' not in backend.calls[-1][1]
                assert scene.audio.plays == 0
                scene.read.click()
                assert wait_for(app, lambda: scene.board.turn['speaker'][0] == 'done')
                assert scene.audio.plays == 1 and scene.board.turn['model'][0] == 'off'
                archived = Path(directory) / 'saved.smd'
                scene.save_file(archived)
                assert json.loads(archived.read_text(encoding='utf-8')) == fixture
                assert FAKE_SPEECH not in archived.read_text(encoding='utf-8')
                scene.audio.inputs.clear()
                scene.audio.devices_changed.emit()
                assert '사용 가능 장치 없음' in scene.devices_note.text()
                scene.load_file(archived)
                assert scene.speaker.currentData() is None and scene.board.turn['speaker'][0] == 'idle'
                missing = {**fixture, 'model': {'provider': 'missing', 'id': 'fixture-chat'}}
                save_scene(archived, missing)
                prior_calls = len(backend.calls)
                scene.load_file(archived)
                scene.send.click()
                assert scene.board.turn['model'][0] == 'failed' and len(backend.calls) == prior_calls
        finally:
            window.close()
    audio_clock_check(app)
    print('Provider registration, settings conflicts, SMD privacy, signal cancellation, and bounded audio passed.')


if __name__ == '__main__':
    main()
