from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integrations/ai-project'))
from install import install
from newai_broadcast_command import Console
from ua_console_link import ConsoleLink
from ua_live import Session


class BroadcastConsoleTests(unittest.TestCase):
    @staticmethod
    def wait_until(check):
        end = monotonic() + 3
        while monotonic() < end:
            if result := check():
                return result
            sleep(.02)
        raise AssertionError('expected relay state did not arrive')

    def test_new_command_is_opt_in_and_leaves_the_legacy_files_alone(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            commands = root / 'src/commands'
            commands.mkdir(parents=True)
            (commands / '__init__.py').write_text('# original loader\n', encoding='utf-8')
            (root / 'src/chatbot.py').write_text('# original model\n', encoding='utf-8')
            (root / 'original.dll').write_bytes(b'fixture')
            before = {file.relative_to(root): file.read_bytes() for file in root.rglob('*') if file.is_file()}
            install(root, broadcast_cli=True)
            install(root, broadcast_cli=True)
            after = {file.relative_to(root): file.read_bytes() for file in root.rglob('*') if file.is_file()}
            self.assertEqual({name: after[name] for name in before}, before)
            self.assertEqual(set(after) - set(before), {Path('src/commands/newai_broadcast/__init__.py'),
                                                         Path('src/commands/newai_broadcast/ua_live_notes.py')})
            path = commands / 'newai_broadcast/__init__.py'
            spec = spec_from_file_location('test_installed_console', path)
            module = module_from_spec(spec)
            sys.modules[spec.name] = module
            try:
                spec.loader.exec_module(module)
                self.assertTrue(callable(module.run))
            finally:
                sys.modules.pop(spec.name, None)
                sys.modules.pop(spec.name + '.ua_live_notes', None)
            path.write_text('# my own changes\n', encoding='utf-8')
            with self.assertRaises(FileExistsError):
                install(root, broadcast_cli=True)
            self.assertEqual(path.read_text(encoding='utf-8'), '# my own changes\n')

    def test_console_exclusively_approves_live_and_rehearses_without_output(self):
        for rehearsal in (True, False):
            with self.subTest(rehearsal=rehearsal):
                self.check_flow(rehearsal)

    def check_flow(self, rehearsal):
        obs = None if rehearsal else Mock()
        bridge = Mock()
        bridge.broadcast_candidate.return_value = ['공방에 오신 분들 반갑습니다.']

        def emit(event, **fields):
            link.publish(event, fields)

        session = Session(emit, rehearsal=rehearsal)
        with ConsoleLink(session) as link:
            code = link.code
            self.assertEqual(link.server.server_address[0], '127.0.0.1')
            with self.assertRaises(RuntimeError):
                Console(f'{link.server.server_port}.{"0" * 64}')
            client = Console(code)
            self.assertEqual(client.rehearsal, rehearsal)
            with self.assertRaises(RuntimeError):
                Console(code)  # An old copy cannot pair another controller.
            with self.assertRaises(RuntimeError):
                client.request('configure', detect=True, execute=True, auto=['shake'])
            frames = BytesIO(b'{"op":"talk","text":"GUI cannot submit in console mode"}\n')

            def keep_open(_):
                raw = frames.read()
                if not raw:
                    raise EOFError('unit fixture does not close the real GUI stdin')
                return raw

            with unittest.mock.patch.object(session, 'stop'):
                with self.assertRaises(EOFError):
                    session.commands(keep_open, console=True)
            self.assertIsNone(session.state.host)

            thread = Thread(target=session.run, args=(bridge,), kwargs={'obs': obs}, daemon=True)
            thread.start()
            try:
                client.request('viewer' if rehearsal else 'talk', text='리허설 멘트, 한 줄 부탁드립니다.')
                draft = self.wait_until(lambda: client.request('poll')['draft'])
                client.request('review', id='previous-draft', approve=True)
                if obs:
                    obs.update_obs_text.assert_not_called()
                client.request('review', id=draft['id'], approve=True)
                self.wait_until(lambda: client.request('poll')['status'] == ('rehearsed' if rehearsal else 'sent'))
                if obs:
                    obs.update_obs_text.assert_called_once_with('Answer Text', draft['text'])
                else:
                    self.assertEqual(client.request('poll')['preview'], draft['text'])
                    bridge.read_aloud.assert_not_called()
                client.request('leave')
                with self.assertRaises(RuntimeError):
                    client.request('poll')
            finally:
                session.stop()
                thread.join(3)

    def test_controller_loses_permission_when_heartbeat_expires(self):
        session = Session(Mock(), rehearsal=True)
        times = [0.]
        with ConsoleLink(session, clock=lambda: times[0], heartbeat_seconds=4) as link:
            client = Console(link.code)
            times[0] = 5.
            self.assertTrue(link.expired())
            with self.assertRaises(RuntimeError):
                client.request('talk', text='시간이 지나 실행되지 않음')
