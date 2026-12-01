import copy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integrations/ai-project'))
from ua_config import ConfigFile, ModelKeys, validate
from ua_scene import EXAMPLE, open_scene, save_scene
from ua_setup import OFFICIAL


class WorkbenchPreferences(unittest.TestCase):
    def test_file_changes_conflict_invalid_file_and_reopen(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'workbench.json'
            state = ConfigFile(path, None)
            state.save({**state.current, 'preset': 'fast'})
            path.write_text('{"preset":"balanced"}', encoding='utf-8')
            self.assertTrue(state.poll(dirty=False))
            self.assertEqual(state.current['preset'], 'balanced')
            path.write_text('{"preset":"quality"}', encoding='utf-8')
            self.assertFalse(state.poll(dirty=True))
            self.assertEqual(state.pending['preset'], 'quality')
            with self.assertRaises(RuntimeError):
                state.save({**state.current, 'obs': True})
            state.keep_screen()
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['preset'], 'quality')
            state.save({**state.current, 'obs': True})
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['preset'], 'balanced')
            path.write_text('{"preset":"quality"}', encoding='utf-8')
            self.assertFalse(state.poll(dirty=True))
            state.accept_file()
            for damaged in ('{"preset":', '{"preset":"broken"}', '{"preset":"fast","preset":"quality"}',
                            '{"providers":{"lab":{"type":"ollama","url":"http://localhost","api_key":"do-not-copy"}}}',
                            '{"ua_model":{"provider":"missing","id":"test"}}'):
                path.write_text(damaged, encoding='utf-8')
                self.assertFalse(state.poll(dirty=False))
                self.assertTrue(state.issue)
                self.assertEqual(state.current['preset'], 'quality')
                with self.assertRaises(RuntimeError):
                    state.save(state.current)
                self.assertEqual(path.read_text(encoding='utf-8'), damaged)
                recovered = ConfigFile(path, None)
                self.assertEqual(recovered.current['preset'], 'quality')
                self.assertNotIn('do-not-copy', recovered.recovery.read_text(encoding='utf-8'))
            path.unlink()
            self.assertFalse(state.poll(dirty=False))
            self.assertTrue(state.issue)
            self.assertFalse(path.exists())

    def test_provider_config_bounds_and_unapproved_cloud_registration(self):
        gemini = {'type': 'gemini', 'url': OFFICIAL['gemini'], 'label': '테스트'}
        self.assertEqual(validate({'providers': {'gemini': gemini}})['providers']['gemini'], gemini)
        for override in ({'url': 'https://example.com/v1beta'}, {'skip_catalog': True}, {'allow_remote': 'true'},
                         {'url': OFFICIAL['gemini'] + '?key=pasted'}, {'key_env': 'GH_TOKEN'}, {'password': 'keep-out'}):
            with self.assertRaises(RuntimeError):
                validate({'providers': {'gemini': {**gemini, **override}}})
        with self.assertRaises(RuntimeError):
            validate({'ua_model': {'provider': 'gemini', 'id': 'models/gemini-example'}, 'providers': {'gemini': gemini}})
        with self.assertRaises(RuntimeError):
            validate({'ua_model': {'id': 'fast', 'device': 'cpu', 'cpu_fallback': True}})

    def test_model_key_scope_and_explicit_vault_only(self):
        keys = ModelKeys()
        one = {'type': 'openai-compatible', 'url': 'http://localhost:1234/v1'}
        two = {**one, 'url': 'http://localhost:1235/v1'}
        with patch('ua_config.vault_entry', return_value='') as vault:
            keys.remember('lab', one, 'session-only-fixture')
            vault.assert_not_called()
            self.assertEqual(keys.get('lab', one), 'session-only-fixture')
            self.assertIsNone(keys.get('lab', two))
            self.assertIsNone(keys.get('different-alias', one))
            keys.remember('lab', one, 'saved-fixture', keep=True)
            self.assertEqual(vault.call_args.kwargs, {'value': 'saved-fixture'})


class SceneDocument(unittest.TestCase):
    def test_only_portable_intentions_are_serialized(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'scene.smd'
            scene = {**EXAMPLE, 'routing': {'microphone': True, 'speaker': True}, 'model': {'provider': 'lab', 'id': 'model-v1'}}
            save_scene(path, scene)
            self.assertEqual(open_scene(path), scene)  # A model reference can be missing on this PC.
            original = path.read_bytes()
            for section, key in [(None, 'transcript'), (None, 'recording'), ('model', 'key_env'), ('model', 'url'),
                                 ('routing', 'device_id'), ('routing', 'device_name'), ('virtual', 'history')]:
                leaking = copy.deepcopy(scene)
                (leaking if section is None else leaking[section])[key] = 'PRIVATE-EXAMPLE'
                with self.assertRaises(RuntimeError):
                    save_scene(path, leaking)
                self.assertEqual(path.read_bytes(), original)
            for invalid in ('{"schema":1,"schema":1}', '[' * 2000 + ']' * 2000, ' ' * 9000):
                path.write_text(invalid, encoding='utf-8')
                with self.assertRaises(RuntimeError):
                    open_scene(path)
