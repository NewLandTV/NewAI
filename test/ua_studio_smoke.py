"""Offscreen checks after opening the extracted Windows installer (no live connections)."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'integrations/ai-project'))

from PySide6.QtWidgets import QApplication, QMessageBox

from ua_broadcast import AUTO_MESSAGES
from ua_setup import DEFAULTS
from ua_studio import create_panel


def wait_for(app, check, timeout=8):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        app.processEvents()
        if check():
            return True
        sleep(.02)
    return False


def main():
    app = QApplication([])
    with patch('ua_studio.read_config', return_value=dict(DEFAULTS)), patch('ua_studio.write_config'):
        window = create_panel()
        window.resize(660, 760)
        window.show()
        window.tabs.setCurrentIndex(1)
        app.processEvents()
        if path := os.environ.get('NEWAI_SMOKE_SCREEN'):
            assert window.grab().save(path + '.png')
            window.resize(530, 660)
            app.processEvents()
            assert window.grab().save(path + '-compact.png')
        try:
            with patch.object(window, 'checked_python', return_value=sys.executable):
                try:
                    window.launch_relay(automatic=True)
                    raise AssertionError('automatic without destinations/video')
                except RuntimeError as error:
                    assert 'YouTube 영상 ID' in str(error)
                window.entries['obs'].setChecked(True)
                window.entries['video'].setText('abcdefghijk')
                with patch('ua_studio.shutil.which', return_value='terminal'), \
                        patch('ua_studio.subprocess.Popen') as start_console:
                    window.launch_relay()
                    assert '--auto' not in start_console.call_args.args[0]
                    window.relay = None
                with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No), \
                        patch.object(window, 'start') as start:
                    window.launch_relay(automatic=True)
                    start.assert_not_called()
                with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes), \
                        patch.object(window, 'start') as start:
                    window.launch_relay(automatic=True)
                    assert '--auto' in start.call_args.args[1] and start.call_args.kwargs['live'] == 'auto'
                assert 'automatic' not in window.values()

            with TemporaryDirectory() as directory:
                marker = Path(directory) / 'output-if-not-stopped'
                child = f'import time; time.sleep(3); open({str(marker)!r}, "w").close()'
                ready = '[자동 출력] ' + AUTO_MESSAGES['auto_ready']
                relay = ('import subprocess, sys, time\n'
                         f'subprocess.Popen([sys.executable, "-c", {child!r}], '
                         'stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n'
                         f'print({ready!r}, flush=True)\n'
                         'time.sleep(10)\n')
                window.start('준비', [sys.executable, '-c', relay], {**os.environ, 'PYTHONIOENCODING': 'utf-8'}, live='auto')
                window.stop.setText('자동 출력 중지')
                assert wait_for(app, lambda: window.status.text() == AUTO_MESSAGES['auto_ready'])
                window.stop.click()
                assert wait_for(app, lambda: window.process is None)
                assert window.status.text() == AUTO_MESSAGES['auto_ended']
                assert not wait_for(app, marker.exists, timeout=3.1), 'the stopped relay still had an output child'
                print('Manual default, explicit opt-in, and automatic stop of the process tree passed.')
        finally:
            window.close()


if __name__ == '__main__':
    main()
