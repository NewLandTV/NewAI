import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'integrations/ai-project'))
import ua_setup
from install import install
from workbench_client import Workbench


class WorkbenchTests(unittest.TestCase):
    def test_migrate_without_overwriting_legacy_and_preserve_agent_assignments(self):
        with TemporaryDirectory() as directory:
            legacy = Path(directory) / 'studio-dev.json'
            path = Path(directory) / 'workbench.json'
            source = '{"preset":"balanced","obs":true}'
            legacy.write_text(source, encoding='utf-8')
            with patch.multiple(ua_setup, CONFIG=path, LEGACY=legacy):
                config = ua_setup.read_config(path)
            self.assertEqual(config['preset'], 'balanced')
            agent_id = 'a' * 32
            config.update(python=str(ROOT / 'Python with spaces/python.exe'), node=str(ROOT / 'Node with spaces/node.exe'),
                          agents=[dict(id=agent_id, name='편집자', preset='fast', instructions='짧게', voice=False,
                                       secret='never save this')], discord_agent=agent_id, ai_agent='deleted')
            ua_setup.write_config(config, path)
            restored = ua_setup.read_config(path)
            self.assertEqual(restored['discord_agent'], agent_id)
            self.assertEqual(restored['ai_agent'], 'ua')
            self.assertEqual(restored['node'], config['node'])
            self.assertTrue(restored['obs'])
            self.assertNotIn('never save this', path.read_text(encoding='utf-8'))
            self.assertEqual(legacy.read_text(encoding='utf-8'), source)
            self.assertNotEqual(ua_setup.runtime_python(selected=restored['python']), ua_setup.runtime_python())

    def test_new_command_does_not_change_old_integration_and_resets_its_own_history(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            commands = root / 'src/commands'
            commands.mkdir(parents=True)
            (commands / '__init__.py').touch()
            (commands.parent / 'chatbot.py').touch()
            install(root, versioned=True)
            old = commands / 'newai_ua_dev_v13/__init__.py'
            before = old.read_bytes()
            ticket = root / 'settings/session'
            install(root, ticket=ticket)
            install(root, ticket=ticket)
            self.assertEqual(old.read_bytes(), before)
            entry = commands / 'newai_workbench/__init__.py'
            spec = importlib.util.spec_from_file_location('test_installed_workbench', entry)
            loaded = importlib.util.module_from_spec(spec)
            with patch.dict(sys.modules, {spec.name: loaded}):
                spec.loader.exec_module(loaded)
                first, second = loaded.create_provider(), loaded.create_provider()
                self.assertEqual(first.client.ticket, ticket)
                first.client = Mock()
                second.client = Mock()
                for client in (first.client, second.client):
                    client.request.return_value = '답변'
                for provider, prompt in ((first, 'A'), (second, 'B'), (first, 'C')):
                    self.assertEqual(list(provider.get_response(prompt)), ['답변'])
                self.assertEqual(first.client.request.call_args.kwargs['history'][0]['user'], 'A')
                self.assertEqual(second.client.request.call_args.kwargs['history'], [])
                first.reset()
                list(first.get_response('D'))
                self.assertEqual(first.client.request.call_args.kwargs['history'], [])

    def test_old_service_session_never_sends_history_to_a_new_session(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'session'
            client = Workbench(path, 'ai-project')
            client.session_key = 'a' * 64
            path.write_text(json.dumps({'port': 12345, 'key': 'b' * 64}), encoding='utf-8')
            with patch('workbench_client.http.client.HTTPConnection') as http, self.assertRaisesRegex(RuntimeError, '다시 시작'):
                client.request('answer', prompt='새 질문', history=[{'user': '예전 질문', 'assistant': '예전 답변'}])
            http.assert_not_called()


if __name__ == '__main__':
    unittest.main()
