"""Offscreen, interactive workbench checks without real accounts or devices."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'integrations/ai-project'))

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from ua_config import ConfigFile
from ua_studio import DISCORD_STATUS, LIVE_NOTES, create_panel


def wait_for(app, check, timeout=8):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        app.processEvents()
        if check():
            return True
        sleep(.02)
    return False


def start_fixture(window, lane, source, *, stream=False):
    command = window.job_command([sys.executable, '-u', '-c', source], stream=stream)
    lane.start(command, {**os.environ, 'PYTHONIOENCODING': 'utf-8'}, ROOT, stream=stream)


def check_lanes(app, window, profile):
    discord = '\n'.join([*(f'print("NEWAI_STATUS {code}", flush=True)' for code in ('bot_ready', 'voice_files')),
                         'import time; time.sleep(30)'])
    broadcast = '''import json, sys
def emit(event, **fields):
    print('NEWAI_LIVE ' + json.dumps(dict(event=event, **fields)), flush=True)
emit('ready', live=True)
emit('catalog', model='fixture', keys={'spin-id': '회전'}, head=True)
for line in sys.stdin:
    data = json.loads(line)
    if data['op'] == 'talk':
        emit('draft', id='draft-1', text=data['text'])
    if data['op'] == 'review' and data['id'] == 'draft-1' and data['approve'] is True:
        emit('status', code='rehearsed')
    if data['op'] == 'stop':
        sys.exit(0)
'''
    window.discord_stop.setEnabled(True)
    window.broadcast_stop.setEnabled(True)
    start_fixture(window, window.discord_lane, discord)
    window.broadcast_has_motion = True
    start_fixture(window, window.broadcast_lane, broadcast, stream=True)
    assert wait_for(app, lambda: window.broadcast_ready and window.actions.model == 'fixture' and
                    window.discord_audio_state.text() == DISCORD_STATUS['voice_files'])
    assert window.discord_state.text() == DISCORD_STATUS['bot_ready']
    assert not window.actions.execute.isEnabled()
    window.actions.detect.click()
    window.actions.execute.click()
    assert window.actions.auto_button.isEnabled() and window.actions.auto_kind is None
    with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No):
        window.actions.auto_button.click()
        assert window.actions.auto_kind is None
    with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
        window.actions.auto_button.click()
        assert window.actions.auto_kind is not None
    window.actions.catalog('other-model', {}, True)
    assert not window.actions.execute.isChecked() and window.actions.auto_kind is None
    window.discord_stop.click()
    assert wait_for(app, lambda: window.discord_lane.process is None)
    assert window.broadcast_lane.process is not None and window.broadcast_ready
    window.broadcast_input.setText('진행자 시험 질문')
    window.broadcast_send.click()
    assert wait_for(app, lambda: window.broadcast_draft.text() == '진행자 시험 질문')
    window.broadcast_approve.click()
    assert wait_for(app, lambda: window.broadcast_status.text() == LIVE_NOTES['rehearsed'])
    start_fixture(window, window.discord_lane, discord)
    assert wait_for(app, lambda: window.discord_audio_state.text() == DISCORD_STATUS['voice_files'])
    window.broadcast_stop.click()
    assert wait_for(app, lambda: window.broadcast_lane.process is None)
    assert window.discord_lane.process is not None and not window.actions.execute.isChecked()

    marker = profile / 'output-if-not-stopped'
    child = f'import time; time.sleep(3.5); open({str(marker)!r}, "w").close()'
    stubborn = ('import subprocess, sys, time\n'
                f'subprocess.Popen([sys.executable, "-c", {child!r}], stdin=subprocess.DEVNULL, '
                'stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n'
                'print(\'NEWAI_LIVE {"event":"ready"}\', flush=True)\n'
                'time.sleep(25)\n')
    start_fixture(window, window.broadcast_lane, stubborn, stream=True)
    assert wait_for(app, lambda: window.broadcast_ready)
    window.stop_broadcast()
    assert wait_for(app, lambda: window.broadcast_lane.process is None)
    assert not wait_for(app, marker.exists, timeout=3.6), 'the stopped relay still had an output child'
    assert window.discord_lane.process is not None
    window.discord_lane.stop()
    assert wait_for(app, lambda: window.discord_lane.process is None)


def check_link(app, window, profile):
    foreign = profile / 'Ai-project fixture'
    foreign.mkdir()
    marker = foreign / 'existing.txt'
    marker.write_text('keep this', encoding='utf-8')

    class Model:
        def request(self, operation, *, prompt, history, local_only, cancel):
            assert operation == 'answer' and history == [] and local_only and not cancel.is_set()
            return '메아리: ' + prompt

    with patch.object(window, 'service_client', return_value=lambda _: Model()):
        panel = window.link_panel
        panel.toggle.click()
        assert panel.address.text().startswith('http://127.0.0.1:')
        panel.copy.click()
        key = QApplication.clipboard().text()
        assert len(key) == 64
        panel.check.click()
        assert wait_for(app, lambda: '연결 응답을 받았어요' in panel.reply.text())
        panel.prompt.setText('공방 조명')
        panel.talk.click()
        assert wait_for(app, lambda: panel.reply.text() == '시험 답변: 메아리: 공방 조명')
        panel.toggle.click()
        assert not panel.address.text() and not panel.link and not QApplication.clipboard().text()
    assert list(foreign.iterdir()) == [marker] and marker.read_text(encoding='utf-8') == 'keep this'
    assert key not in window.settings.path.read_text(encoding='utf-8')


def main():
    app = QApplication([])
    if font := os.environ.get('NEWAI_SMOKE_FONT'):
        assert QFontDatabase.addApplicationFont(font) >= 0
    with TemporaryDirectory() as profile:
        profile = Path(profile)
        window = create_panel(settings=ConfigFile(profile / 'workbench.json', None), ticket=profile / 'session')
        window.resize(860, 820)
        window.show()
        assert window.tabs.tabText(0) == '실행 준비'
        assert window.tabs.count() == 6 and not window.windowIcon().pixmap(64, 64).isNull()
        assert [window.broadcast_tabs.tabText(i) for i in range(2)] == ['출력·진행석', 'Ai-project']
        assert window.broadcast_tabs.tabText(2) == '마인크래프트'
        assert window.game_agent.text() == window.entries['broadcast_agent'].currentText()
        assert not window.game_lane.process and not window.game_pending
        window.game_port.setText('65536')
        window.game_button.click()
        assert not window.game_lane.process and not window.service
        window.game_port.setText('55916')
        assert [window.agent_tabs.tabText(i) for i in range(2)] == ['프로필', '모델 연결']
        assert not window.actions.detect.isChecked() and not window.actions.execute.isChecked()
        app.processEvents()
        if path := os.environ.get('NEWAI_SMOKE_SCREEN'):
            assert window.grab().save(path + '.png')
            window.resize(530, 660)
            app.processEvents()
            assert window.grab().save(path + '-compact.png')
        window.tabs.setCurrentIndex(5)
        with patch.object(window, 'send_action') as send:
            next(button for button in window.findChildren(QPushButton) if button.text() == '!spin').click()
            assert '승인 대기' in window.actions.demo_state.text()
            window.actions.demo_approve.click()
            assert '모의 실행 완료' in window.actions.demo_state.text() and '실제 신호 없음' in window.actions.demo_state.text()
            next(button for button in window.findChildren(QPushButton) if button.text() == '!rainbow').click()
            window.actions.demo_skip.click()
            assert '미실행' in window.actions.demo_state.text()
            send.assert_not_called()
        window.actions.detect.click()
        window.actions.text.setText('유아, 고개를 좌우로 흔들어 줘')
        window.actions.test_text()
        assert '감지만 했어요' in window.actions.note.text()
        if path:
            app.processEvents()
            assert window.grab().save(path + '-actions-compact.png')
            window.resize(780, 920)
            app.processEvents()
            assert window.grab().save(path + '-actions.png')
        window.actions.detect.click()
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
                window.start('시험', [sys.executable, '-c', child], {**os.environ, 'PYTHONIOENCODING': 'utf-8'}, live='discord-check')
                assert wait_for(app, lambda: window.process is None)
                assert window.status.text() == expected
                if path and status == 'voice_stt_timeout':
                    app.processEvents()
                    assert window.grab().save(path + '-voice-timeout.png')

            with patch.object(window, 'checked_python', return_value=sys.executable), \
                    patch.object(window, 'shared_env', side_effect=lambda _, env: env), \
                    patch.object(window, 'start_service'):
                try:
                    window.launch_relay(automatic=True)
                    raise AssertionError('automatic without destinations/video')
                except RuntimeError as error:
                    assert 'YouTube 영상 ID' in str(error)
                window.entries['obs'].setChecked(True)
                window.entries['video'].setText('abcdefghijk')
                window.service_config = 'fixture'
                with patch.object(window.broadcast_lane, 'start') as start:
                    window.launch_relay(rehearsal=True)
                    args, env, _ = start.call_args.args
                    assert '--rehearsal' in args and '--video-id' not in args and '--obs' not in args
                    assert 'NEWAI_OBS_PASSWORD' not in env
                with patch.object(window.broadcast_lane, 'start') as start:
                    window.launch_relay()
                    assert '--auto' not in start.call_args.args[0] and start.call_args.kwargs['stream']
                with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No), \
                        patch.object(window.broadcast_lane, 'start') as start:
                    window.launch_relay(automatic=True)
                    start.assert_not_called()
                with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes), \
                        patch.object(window.broadcast_lane, 'start') as start:
                    window.launch_relay(automatic=True)
                    assert '--auto' in start.call_args.args[0] and start.call_args.kwargs['stream']
                assert 'automatic' not in window.values()
                window.service_config = None
            check_lanes(app, window, profile)
            check_link(app, window, profile)
            print('Workbench: explicit approval, independent lanes, job cleanup, and real loopback dialogue passed.')
        finally:
            window.close()


if __name__ == '__main__':
    main()
