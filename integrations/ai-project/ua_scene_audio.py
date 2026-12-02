"""Explicit, bounded Qt audio I/O; all samples are transient buffers."""
from array import array
import sys

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Qt, QThread, QTimer, Signal, Slot

try:
    import audioop  # The Windows workbench uses Python 3.11.
    from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QAudioSource, QMediaDevices
except (ImportError, OSError):
    QMediaDevices = None


RATE = 48_000
MIC_SECONDS = 5
MAX_MIC_BYTES = RATE * MIC_SECONDS * 4


def convert(pcm, in_rate, in_channels, out_rate, out_channels):
    if not pcm or in_channels not in (1, 2) or out_channels not in (1, 2) or len(pcm) % (2 * in_channels):
        raise RuntimeError('장치에서 쓸 수 있는 음성 형식을 받지 못했어요. 다른 장치를 선택해 주세요.')
    if in_rate != out_rate:
        pcm, _ = audioop.ratecv(pcm, 2, in_channels, in_rate, out_rate, None)
    if in_channels == out_channels:
        return pcm
    return audioop.tostereo(pcm, 2, 1, 1) if out_channels == 2 else audioop.tomono(pcm, 2, .5, .5)


def audio_format(device):
    fmt = QAudioFormat()
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    for rate, channels in ((RATE, 2), (RATE, 1), (44_100, 2), (44_100, 1), (16_000, 1)):
        fmt.setSampleRate(rate)
        fmt.setChannelCount(channels)
        if device.isFormatSupported(fmt):
            return fmt
    fmt = device.preferredFormat()
    if (fmt.isValid() and fmt.channelCount() in (1, 2) and 8_000 <= fmt.sampleRate() <= 192_000 and
            fmt.sampleFormat() in (QAudioFormat.SampleFormat.Int16, QAudioFormat.SampleFormat.Int32,
                                   QAudioFormat.SampleFormat.UInt8, QAudioFormat.SampleFormat.Float)):
        return fmt
    raise RuntimeError('이 장치의 음성 형식을 사용할 수 없어요. 다른 장치를 골라 주세요.')


def as_int16(pcm, fmt):
    sample = fmt.sampleFormat()
    if sample == QAudioFormat.SampleFormat.Float:
        floats = array('f')
        floats.frombytes(pcm)
        return array('h', (int(max(-1., min(1., value)) * 32767) for value in floats)).tobytes()
    if sample == QAudioFormat.SampleFormat.UInt8:
        return audioop.lin2lin(audioop.bias(pcm, 1, -128), 1, 2)
    return audioop.lin2lin(pcm, 4, 2) if sample == QAudioFormat.SampleFormat.Int32 else pcm


def from_int16(pcm, fmt):
    sample = fmt.sampleFormat()
    if sample == QAudioFormat.SampleFormat.Float:
        samples = array('h')
        samples.frombytes(pcm)
        return array('f', (value / 32768 for value in samples)).tobytes()
    if sample == QAudioFormat.SampleFormat.UInt8:
        return audioop.bias(audioop.lin2lin(pcm, 2, 1), 1, 128)
    return audioop.lin2lin(pcm, 2, 4) if sample == QAudioFormat.SampleFormat.Int32 else pcm


class AudioRun(QObject):
    """Own the device clock independently of the window's file dialogs and event loop."""
    finished = Signal(int, object, object)

    def __init__(self):
        super().__init__()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.timeout)
        self.unit = self.stream = self.mode = self.sequence = None
        self.buffer = bytearray()

    @Slot(int, object)
    def capture(self, sequence, device):
        self.stop()
        self.mode, self.sequence = 'mic', sequence
        try:
            self.fmt = audio_format(device)
            self.unit = unit = QAudioSource(device, self.fmt, self)
            self.limit = MIC_SECONDS * self.fmt.sampleRate() * self.fmt.bytesPerFrame()
            self.timer.start(MIC_SECONDS * 1000)
            self.stream = unit.start()
            if not self.stream or unit.error() != QAudio.Error.NoError:
                raise RuntimeError()
            unit.stateChanged.connect(lambda state: self.state_changed(unit, state))
            self.stream.readyRead.connect(self.drain)
            self.drain()
        except (RuntimeError, OSError, ValueError):
            self.finish(error='마이크를 열지 못했어요. 장치와 마이크 권한을 확인해 주세요.')

    def drain(self):
        if self.mode != 'mic' or self.stream is None:
            return
        remaining = self.limit - len(self.buffer)
        self.buffer.extend(bytes(self.stream.read(min(remaining, self.stream.bytesAvailable()))))
        if len(self.buffer) >= self.limit:
            self.recorded()

    def recorded(self):
        fmt, seq = self.fmt, self.sequence
        frame = fmt.bytesPerFrame()
        raw = bytes(self.buffer[:len(self.buffer) // frame * frame])
        self.stop()  # Release the microphone before converting or sending any samples.
        try:
            pcm = as_int16(raw, fmt)
            pcm = convert(pcm, fmt.sampleRate(), fmt.channelCount(), RATE, 2)
            if sys.byteorder != 'little':
                pcm = audioop.byteswap(pcm, 2)
        except (RuntimeError, audioop.error, ValueError):
            self.finished.emit(seq, None, '마이크에서 음성을 받지 못했어요. 장치와 권한을 확인하거나 글을 입력해 주세요.')
            return
        self.finished.emit(seq, pcm[:MAX_MIC_BYTES], None)

    @Slot(int, object, object)
    def play(self, sequence, device, pcm):
        self.stop()
        self.mode, self.sequence = 'speaker', sequence
        try:
            fmt = audio_format(device)
            if sys.byteorder != 'little':
                pcm = audioop.byteswap(pcm, 2)
            samples = convert(pcm, RATE, 2, fmt.sampleRate(), fmt.channelCount())
            self.stream = QBuffer(self)
            self.stream.setData(QByteArray(from_int16(samples, fmt)))
            self.stream.open(QIODevice.OpenModeFlag.ReadOnly)
            self.unit = unit = QAudioSink(device, fmt, self)
            self.timer.start(round(len(pcm) / 192 + 7_000))
            unit.start(self.stream)
            unit.stateChanged.connect(lambda state: self.state_changed(unit, state))
            self.state_changed(unit, unit.state())
        except (RuntimeError, OSError, ValueError):
            self.finish(error='스피커를 열지 못했어요. 장치와 음성 형식을 확인해 주세요.')

    def state_changed(self, unit, state):
        if self.unit is not unit:
            return
        if state == QAudio.State.StoppedState:
            title = '마이크' if self.mode == 'mic' else '스피커'
            self.finish(error=f'{title}가 중간에 멈췄어요. 장치 연결이나 사용 권한을 확인해 주세요.')
        elif (self.mode == 'speaker' and state == QAudio.State.IdleState and self.stream.atEnd()):
            if self.unit.error() in (QAudio.Error.NoError, QAudio.Error.UnderrunError):
                self.finish(True)
            else:
                self.finish(error='스피커에서 소리를 내지 못했어요. 장치를 다시 선택해 주세요.')

    def timeout(self):
        if self.mode == 'mic':
            self.drain()
            if self.mode == 'mic':
                self.recorded()
        elif self.mode == 'speaker':
            self.finish(error='소리 재생을 끝내지 못했어요. 스피커 연결을 확인해 주세요.')

    def finish(self, value=None, *, error=None):
        seq = self.sequence
        self.stop()
        if seq is not None:
            self.finished.emit(seq, value, error)

    @Slot()
    def stop(self):
        unit, stream, mode = self.unit, self.stream, self.mode
        self.unit = self.stream = self.sequence = self.mode = None
        self.timer.stop()
        self.buffer.clear()
        if unit:
            unit.stop()
            unit.deleteLater()
        if stream and mode == 'speaker':
            stream.close()
            stream.setData(QByteArray())
            stream.deleteLater()

    @Slot()
    def shutdown(self):
        self.stop()
        QThread.currentThread().quit()


class SceneAudio(QObject):
    devices_changed = Signal()
    record_requested = Signal(int, object)
    play_requested = Signal(int, object, object)
    stop_requested = Signal()
    close_requested = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.media = QMediaDevices(self) if QMediaDevices else None
        if self.media:
            self.media.audioInputsChanged.connect(self.devices_changed)
            self.media.audioOutputsChanged.connect(self.devices_changed)
        self.thread_ = self.worker = self.done = None
        self.sequence = 0

    def devices(self, capture):
        if self.media is None:
            return []
        return self.media.audioInputs() if capture else self.media.audioOutputs()

    def require_device(self, device, capture):
        title = '마이크' if capture else '스피커'
        if self.media is None:
            raise RuntimeError('장면 음성 장치 도구가 없어요. 설치를 확인하거나 글로 대화해 주세요.')
        if device is None or not any(item.id() == device.id() for item in self.devices(capture)):
            raise RuntimeError(f'모델·입출력 선택에서 이 컴퓨터의 {title}를 다시 골라 주세요.')

    def start(self, done):
        self.done = done
        self.sequence += 1
        if self.thread_ is None:
            self.thread_, self.worker = QThread(self), AudioRun()
            self.worker.moveToThread(self.thread_)
            self.record_requested.connect(self.worker.capture)
            self.play_requested.connect(self.worker.play)
            self.stop_requested.connect(self.worker.stop)
            self.close_requested.connect(self.worker.shutdown)
            self.worker.finished.connect(self.finished)
            self.thread_.finished.connect(self.worker.deleteLater)
            self.thread_.start()

    def capture(self, device, done):
        self.require_device(device, True)
        self.start(done)
        self.record_requested.emit(self.sequence, device)

    def play(self, device, pcm, done):
        self.require_device(device, False)
        self.start(done)
        self.play_requested.emit(self.sequence, device, pcm)

    @Slot(int, object, object)
    def finished(self, sequence, value, error):
        if sequence == self.sequence and self.done:
            done, self.done = self.done, None
            done(value, error)

    def stop(self):
        self.done = None
        self.sequence += 1
        if self.thread_:
            self.stop_requested.emit()

    def close(self):
        self.done = None
        if self.thread_:
            self.close_requested.emit()
            self.thread_.wait()
            self.thread_ = self.worker = None
