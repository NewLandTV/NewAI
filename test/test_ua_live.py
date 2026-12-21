from io import BytesIO
import json
from pathlib import Path
import sys
from threading import Event, Thread
from time import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integrations/ai-project'))
from ua_live import Session
from workbench_client import WorkbenchError


class LiveSessionTests(unittest.TestCase):
    def test_game_cue_has_no_viewer_text_and_rehearsal_ignores_game(self):
        emit = Mock()
        session = Session(emit, live=True)
        session.command({'op': 'play', 'kind': 'explore'})
        self.assertEqual(session.play[0], '탐험')
        private = Session(Mock(), rehearsal=True)
        private.command({'op': 'play', 'kind': 'explore'})
        self.assertEqual(private.play[0], '')
        now = int(time() * 1000)
        chat = Mock()
        chat.is_alive.side_effect = [True, False]
        chat.get.return_value.sync_items.return_value = [SimpleNamespace(message='!ua 인사해 주세요', timestamp=now)]
        with patch.object(session.closed, 'wait'):
            session.watch(chat, started=now - 1000)
        emit.assert_any_call('audience', intent='greet')
        self.assertNotIn('인사해 주세요', str(emit.call_args_list))

    def test_manual_preview_rejects_stale_id_and_only_approved_output_can_propose_motion(self):
        frames = []
        released = []
        obs = Mock()
        obs.update_obs_text.side_effect = lambda _, text: released.append(text)

        def emit(event, **data):
            frames.append(event)
            if event == 'draft':
                self.assertFalse(released)
                session.command({'op': 'review', 'id': 'stale', 'approve': True})
                self.assertIsNone(session.state.decision)
                session.command({'op': 'review', 'id': data['id'], 'approve': True})
            if event == 'status' and data.get('code') == 'sent':
                row, = session.actions.snapshot()['pending']
                self.assertEqual(row['source'], 'ua')
                self.assertFalse(row['approved'])
                session.stop()

        session = Session(emit)
        session.actions.connection(True)
        session.command({'op': 'configure', 'detect': True, 'execute': True, 'auto': ['shake']})
        session.command({'op': 'talk', 'text': '방송에서 인사해 주세요'})
        bridge = Mock()
        bridge.broadcast_candidate.return_value = ['유아는 고개를 흔들겠습니다.']
        session.run(bridge, obs=obs, automatic=True)  # Host drafts are manual even in viewer auto-output mode.
        self.assertIn('draft', frames)
        self.assertEqual(released, ['유아는 고개를 흔들겠습니다.'])

    def test_blocked_auto_answer_is_not_an_action_or_obs_output(self):
        def emit(event, **data):
            if event == 'status' and data.get('code') == 'auto_blocked':
                self.assertEqual(session.actions.snapshot()['seen'], 0)
                session.stop()

        session = Session(emit, live=True)
        session.actions.configure(True, True, ['shake'])
        session.actions.connection(True)
        session.state.offer('viewer', '인사해 주세요')
        obs, bridge = Mock(), Mock()
        bridge.broadcast_candidate.return_value = ['유아는 고개를 흔들겠습니다.']
        with patch('ua_director.permits', return_value=False):
            session.run(bridge, obs=obs, automatic=True)
        self.assertEqual(bridge.broadcast_candidate.call_count, 2)
        obs.update_obs_text.assert_not_called()

    def test_empty_host_answer_can_be_retried_then_approved_only_in_rehearsal(self):
        events = []
        bridge = Mock()
        bridge.broadcast_candidate.side_effect = [WorkbenchError('EMPTY_ANSWER'), ['첫 방송에 오신 분들 반갑습니다.']]

        def emit(event, **data):
            events.append((event, data))
            if data.get('code') == 'empty':
                self.assertTrue(data['retry'])
                session.command({'op': 'retry'})
            elif event == 'draft':
                session.command({'op': 'review', 'id': data['id'], 'approve': True})
            elif data.get('code') == 'rehearsed':
                session.stop()

        session = Session(emit, rehearsal=True)
        session.command({'op': 'talk', 'text': '첫 방송에서 인사해 주세요.'})
        session.run(bridge)
        self.assertEqual([call.args for call in bridge.broadcast_candidate.call_args_list], [('첫 방송에서 인사해 주세요.',)] * 2)
        self.assertEqual([call.kwargs['retry'] for call in bridge.broadcast_candidate.call_args_list], [False, True])
        self.assertIn(('preview', {'text': '첫 방송에 오신 분들 반갑습니다.'}), events)
        bridge.read_aloud.assert_not_called()
        self.assertEqual(session.actions.snapshot()['seen'], 0)
        with self.assertRaisesRegex(ValueError, 'output device'):
            session.run(bridge, obs=Mock())

    def test_timeout_rejected_viewer_and_approved_host_history_stays_in_session(self):
        requests = []

        def answer(prompt, **fields):
            requests.append((prompt, fields['source'], fields['history']))
            if len(requests) == 1:
                raise WorkbenchError('TIMEOUT')
            return [f'안녕하세요! 예제 {len(requests)}입니다.']

        bridge = Mock(broadcast_candidate=answer)

        def emit(event, **data):
            if data.get('code') == 'timed_out':
                session.command({'op': 'retry'})
            if event == 'draft':
                session.command({'op': 'review', 'id': data['id'], 'approve': data['source'] == 'host'})
            if data.get('code') == 'rehearsed':
                if len(requests) == 2:
                    session.command({'op': 'viewer', 'text': '!ua 가상 시청자 질문입니다.'})
                else:
                    session.stop()
            if data.get('code') == 'not_shared':
                session.command({'op': 'talk', 'text': '방금 인사에서 이어 주세요.'})

        session = Session(emit, rehearsal=True)
        session.command({'op': 'talk', 'text': '인사해 주세요.'})
        session.run(bridge)
        self.assertEqual([req[1:] for req in requests], [('host', []), ('host', []), ('viewer', []),
                         ('host', [{'user': '인사해 주세요.', 'assistant': '안녕하세요! 예제 2입니다.'}])])
        another = Session(Mock(), rehearsal=True)
        self.assertFalse(another.history)

    def test_cancelled_late_answer_cannot_open_a_draft(self):
        emit, obs = Mock(), Mock()
        session = Session(emit)
        started = []
        entered = Event()

        def answer(_, **fields):
            started.append(fields['cancel'])
            entered.set()
            fields['cancel'].wait(2)
            session.stop()
            return ['취소 뒤 도착한 답.']

        session.command({'op': 'talk', 'text': '시험 질문'})
        runner = Thread(target=session.run, args=(Mock(broadcast_candidate=answer),), kwargs={'obs': obs}, daemon=True)
        runner.start()
        # Wait for an active turn rather than relying on the generation duration.
        self.assertTrue(entered.wait(2))
        session.command({'op': 'cancel'})
        runner.join(3)
        self.assertFalse(runner.is_alive())
        self.assertTrue(started[0].is_set())
        self.assertNotIn('draft', [call.args[0] for call in emit.call_args_list])
        obs.update_obs_text.assert_not_called()

    def test_chat_replays_and_user_identifiers_never_reach_public_queue_state(self):
        session = Session(Mock(), live=True)
        session.actions.configure(True, True, ['spin'])
        session.actions.connection(True)
        now = int(time() * 1000)
        item = lambda text, stamp, id_: SimpleNamespace(message=text, timestamp=stamp, id=id_,
                                                        author=SimpleNamespace(channelId='fake-viewer-id'))
        samples = [item('!ua !spin', now - 25000, 'old'), item('!spin', now + 10, 'first'),
                   item('!spin', now + 10, 'first'), item('!rainbow', now + 11, 'second')]

        chat = Mock()
        chat.is_alive.side_effect = [True, False]
        chat.get.return_value.sync_items.return_value = iter(samples)
        states = []
        with patch.object(session.closed, 'wait', side_effect=lambda _: states.append(session.actions.snapshot())):
            session.watch(chat, started=now - 30000)
        output, = states
        self.assertEqual(output['code'], 'one')
        self.assertEqual(output['seen'], 2)
        self.assertEqual(len(output['pending']), 1)
        self.assertEqual(output['pending'][0]['combined'], 1)
        self.assertNotIn('fake-viewer-id', json.dumps(output))
        self.assertTrue(session.closed.is_set())
        self.assertEqual(session.actions.snapshot()['pending'], [])

    def test_stream_frames_and_stop_without_tail(self):
        frames = BytesIO(b'{"op":"configure","detect":true}\n{"op":"action","text":"!spin"}\n'
                         b'{"op":"stop"}\n{"op":"action","text":"!rainbow"}\n')
        session = Session(Mock(), motion_only=True)
        session.commands(lambda _: frames.read(7))
        self.assertTrue(session.closed.is_set())
        self.assertEqual(session.actions.snapshot()['seen'], 1)
