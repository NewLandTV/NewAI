import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integrations/ai-project'))
from ua_director import Evaluation, Schedule, Turn, candidate, mic_command, run
from ua_setup import builtin_presets, normalize, read_config, runtime_env, service_env, write_config


class DirectorTests(TestCase):
    def test_idle_needs_silence_and_yields_to_priority_input(self):
        now = [0]
        state = Schedule(['블록 집', '도서관'], idle_seconds=15, output_gap=8, clock=lambda: now[0])
        self.assertIsNone(state.pick())
        now[0] = 15
        idle = state.pick()
        self.assertEqual((idle.source, idle.text), ('idle', '블록 집'))
        self.assertTrue(state.begin_review(idle))
        state.offer('viewer', '질문 하나')
        state.offer('viewer', '질문 둘')
        state.offer('mic')
        state.choose('approve')
        self.assertTrue(idle.cancel.is_set())
        self.assertIsNone(state.await_review(idle, 0))
        state.finish()
        self.assertEqual(state.pick().source, 'mic')
        state.finish('답이에요.')
        self.assertIsNone(state.pick())
        now[0] += 8
        viewer = state.pick()
        self.assertEqual((viewer.source, viewer.text), ('viewer', '질문 둘'))
        state.offer('viewer', ' 질문 둘! ')
        state.stop()
        self.assertTrue(viewer.cancel.is_set())
        state.finish()
        self.assertIsNone(state.pick())

    def test_idle_cap_and_reject_cancel_the_current_draft(self):
        now = [0]
        state = Schedule(['하늘'], idle_seconds=15, clock=lambda: now[0])
        for _ in range(2):
            now[0] += 15
            idle = state.pick()
            self.assertTrue(state.begin_review(idle))
            state.choose('reject')
            self.assertTrue(idle.cancel.is_set())
            self.assertIsNone(state.await_review(idle, 0))
            state.finish()
        now[0] += 600
        self.assertIsNone(state.pick())
        state.offer('host', '반가워요')
        self.assertEqual(state.pick().source, 'host')
        state.finish()
        now[0] += 15
        self.assertEqual(state.pick().source, 'idle')

    def test_filtered_output_never_uses_tool_or_false_observation(self):
        bridge, notice = Mock(), Mock()
        bridge.broadcast_candidate.side_effect = [['방금 화면에서 크리퍼를 봤어요.'], ['어떤 블록으로 집을 꾸며 볼까요?']]
        turn = Turn('idle', '블록 집')
        self.assertEqual(candidate(bridge, turn, automatic=True, voice=True, notice=notice), '어떤 블록으로 집을 꾸며 볼까요?')
        self.assertEqual(bridge.broadcast_candidate.call_count, 2)
        notice.assert_called_once_with('auto_retry')
        bridge.broadcast_candidate.side_effect = [['정해진 주제예요.'], ['어떤 장식이 좋을까요, 시·발?']]
        self.assertEqual(candidate(bridge, turn, automatic=True, voice=True, notice=notice), '')
        self.assertEqual(notice.call_args.args, ('auto_blocked',))
        turn.cancel.set()
        with self.assertRaises(InterruptedError):
            candidate(bridge, turn, automatic=True, voice=True, notice=notice)

    def test_director_manual_path_only_sends_the_approved_draft(self):
        for decision in ('approve', 'reject', 'stop'):
            bridge, obs = Mock(), Mock()
            bridge.broadcast_candidate.return_value = ['계단 지붕을 골랐어요.']

            def inputs(state, **_):
                state.offer('host', '은은한 지붕 아이디어')
                with state.wake:
                    while not state.review and state.active:
                        state.wake.wait(.01)
                    while not state.review and not state.stopped:
                        state.wake.wait(.01)
                self.assertFalse(obs.update_obs_text.called)
                if decision != 'stop':
                    state.choose(decision)
                    with state.wake:
                        while state.active and not state.stopped:
                            state.wake.wait(.01)
                state.stop()

            with patch('ua_director.console', inputs), patch('builtins.print'):
                run(bridge, chat=None, parse=None, obs=obs, voice=False, motion=None, automatic=False, topics=[],
                    idle_seconds=15, mic_device=None, evaluation=None, metadata={}, notice=Mock())
            if decision == 'approve':
                obs.update_obs_text.assert_called_once_with('Answer Text', '계단 지붕을 골랐어요.')
            else:
                obs.update_obs_text.assert_not_called()

    def test_evaluation_creates_nothing_until_synthetic_selection(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'selection.jsonl'
            review = Evaluation(path, {'provider': 'builtin', 'model': 'fast', 'secret': 'not saved'})
            self.assertFalse(review.save(Turn('viewer', '실제 질문'), '답'))
            self.assertFalse(review.save(Turn('mic', '시험', True), '답'))
            self.assertFalse(review.save(Turn('host', 'hello@example.org', True), '답'))
            self.assertFalse(review.save(Turn('host', '시험', True), '010-0000-0000으로 연락'))
            self.assertFalse(path.exists())
            self.assertTrue(review.save(Turn('viewer', '가상의 블록 집', True), '어떤 지붕이 좋을까요?'))
            review.close()
            result = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(result, dict(schema=1, synthetic=True, source='viewer', provider='builtin', model='fast',
                                          input='가상의 블록 집', answer='어떤 지붕이 좋을까요?'))
            with self.assertRaises(RuntimeError):
                Evaluation(path, {})

    def test_microphone_command_is_local_bounded_and_no_shell(self):
        with patch('ua_director.sys.platform', 'win32'):
            command = mic_command('ffmpeg.exe', 'Microphone (USB)')
            self.assertEqual(command[6:9], ['dshow', '-i', 'audio=Microphone (USB)'])
        self.assertEqual(command[-9:], ['-t', '5', '-ac', '2', '-ar', '48000', '-f', 's16le', 'pipe:1'])
        with self.assertRaises(RuntimeError):
            mic_command('ffmpeg', '-bad')

    def test_workbench_keeps_selection_and_passes_keys_only_to_service(self):
        remote = {'type': 'openai-compatible', 'url': 'https://example.org/v1', 'allow_remote': True,
                  'key_env': 'NEWAI_MODEL_KEY_LAB'}
        user = dict(id='a' * 32, name='A', instructions='', preset='fast', voice=True,
                    model={'provider': 'builtin', 'id': 'quality', 'device': 'cuda', 'cpu_fallback': True})
        with TemporaryDirectory() as folder, patch.dict(os.environ, {'NEWAI_MODEL_KEY_LAB': 'fixture-only', 'GH_TOKEN': 'fixture-only'}):
            path = Path(folder) / 'workbench.json'
            write_config({'providers': {'remote': remote, 'bad': {**remote, 'token': 'do not persist'}}, 'agents': [user],
                          'ua_model': {'provider': 'remote', 'id': 'test-model'}}, path)
            read = read_config(path)
            self.assertEqual(read['providers'], {'remote': remote, 'bad': {}})
            self.assertEqual(read['agents'], [user])
            self.assertEqual(builtin_presets(read), ('quality',))
            self.assertNotIn('fixture-only', path.read_text(encoding='utf-8'))
            self.assertNotIn('NEWAI_MODEL_KEY_LAB', runtime_env(read))
            self.assertIn('NEWAI_MODEL_KEY_LAB', service_env(read))
            self.assertNotIn('GH_TOKEN', service_env(read))
        self.assertEqual(normalize({'ua_model': None})['ua_model'], {'provider': None})
