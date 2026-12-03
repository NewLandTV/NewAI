"""Independent process ownership for the Discord bot, broadcast, and private motion."""
import json
import os
import signal

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer


def kill_task(process):
    if os.name != 'nt' and process.processId():
        try:
            os.killpg(process.processId(), signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.kill()


class Lane(QObject):
    def __init__(self, parent, *, line, ended):
        super().__init__(parent)
        self.process = None
        self.line, self.ended = line, ended
        self.stream = self.stopping = False

    def start(self, command, env, cwd, *, stream=False):
        if self.process is not None:
            raise RuntimeError('이 연결을 먼저 중지해 주세요.')
        self.stream, self.stopping = stream, False
        process = self.process = QProcess(self)
        if os.name != 'nt':
            process.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
        qenv = QProcessEnvironment()
        for name, value in env.items():
            qenv.insert(name, value)
        process.setProcessEnvironment(qenv)
        process.setStandardErrorFile(QProcess.nullDevice())
        process.setWorkingDirectory(str(cwd))
        pending = b''

        def read():
            nonlocal pending
            raw = bytes(process.readAllStandardOutput())
            if self.process is not process or self.stopping:
                return
            lines = (pending + raw).split(b'\n')
            pending = lines.pop()[-65536:]
            for line in lines:
                if len(line) <= 65536:
                    self.line(line.decode('utf-8', 'replace').rstrip('\r'))

        def finish(code):
            if self.process is not process:
                return
            read()
            self.process = None
            process.deleteLater()
            self.ended(code, self.stopping)

        process.readyReadStandardOutput.connect(read)
        process.finished.connect(lambda code, _: finish(code))
        process.errorOccurred.connect(lambda error: finish(-1) if error == QProcess.ProcessError.FailedToStart else None)
        process.start(command[0], command[1:])

    def send(self, data):
        if not self.stream or self.process is None or self.stopping or self.process.bytesToWrite() > 8192:
            return False
        message = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8') + b'\n'
        return len(message) <= 4096 and self.process.write(message) == len(message)

    def stop(self):
        if not (process := self.process) or self.stopping:
            return
        if self.stream:
            self.send({'op': 'stop'})
            process.closeWriteChannel()
        self.stopping = True
        if self.stream:
            QTimer.singleShot(1400, lambda: kill_task(process) if self.process is process else None)
        else:
            kill_task(process)

    def shutdown(self):
        if process := self.process:
            self.stop()
            if not process.waitForFinished(800) and self.process is process:
                kill_task(process)
                process.waitForFinished(800)
