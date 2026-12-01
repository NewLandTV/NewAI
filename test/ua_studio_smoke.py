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
from ua_config import ConfigFile
from ua_studio import DISCORD_STATUS, create_panel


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
    with TemporaryDirectory() as profile:
        window = create_panel(settings=ConfigFile(Path(profile) / 'workbench.json', None))
        window.resize(660, 760)
        window.show()
        assert window.tabs.tabText(0) == '실행 준비'
        assert window.tabs.count() == 7
        app.processEvents()
        if path := os.environ.get('NEWAI_SMOKE_SCREEN'):
            assert window.grab().save(path + '.png')
            window.resize(530, 660)
            app.processEvents()
            assert window.grab().save(path + '-compact.png')
        window.tabs.setCurrentIndex(1)
        window.new_agent()
        assert not window.values()['agents']
        window.draft['name'].setText('방송 편집자')
        window.draft['instructions'].setText('짧고 명확하게')
        window.save_agent()
        agent, = window.values()['agents']
        assert agent['name'] == '방송 편집자'
        window.entries['ai_agent'].setCurrentIndex(window.entries['ai_agent'].findData(agent['id']))
        assert window.values()['ai_agent'] == agent['id'] and window.values()['discord_agent'] == 'ua'
        if path:
            app.processEvents()
            assert window.grab().save(path + '-agent.png')
        window.tabs.setCurrentIndex(2)
        try:
            with patch.object(window, 'checked_python', return_value=sys.executable), \
                    patch('ua_studio.available_node', return_value='node'), patch.object(window, 'start') as start:
                window.check_discord('voice')
                _, command, env = start.call_args.args
                assert command[-1] == '--check-voice'
                assert env['NEWAI_STUDIO'] == '1' and 'DISCORD_BOT_TOKEN' not in env

            for status, expected in (
                    ('voice_stt_timeout', DISCORD_STATUS['voice_stt_timeout']),
                    ('voice_check_running', '로컬 시험을 끝내지 못했어요. 다시 시험해 주세요.')):
                child = f'print("NEWAI_STATUS {status}", flush=True); raise SystemExit(1)'
                window.start('시험', [sys.executable, '-c', child], os.environ, live='discord-check')
                assert wait_for(app, lambda: window.process is None)
                assert window.status.text() == expected
                if path and status == 'voice_stt_timeout':
                    app.processEvents()
                    assert window.grab().save(path + '-voice-timeout.png')

            status_lines = [f'NEWAI_STATUS {code}' for code in ('bot_ready', 'voice_loading', 'voice_files')]
            child = '\n'.join([*(f'print({line!r}, flush=True)' for line in status_lines), 'import time; time.sleep(10)'])
            window.start('시작', [sys.executable, '-c', child], os.environ, live='discord')
            assert wait_for(app, lambda: window.aux_status.text() == DISCORD_STATUS['voice_files'])
            assert window.status.text() == DISCORD_STATUS['bot_ready']
            window.stop.click()
            assert wait_for(app, lambda: window.process is None)

            with patch.object(window, 'checked_python', return_value=sys.executable), \
                    patch.object(window, 'shared_env', side_effect=lambda _, env: env):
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
