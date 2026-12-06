from io import BytesIO
import json
from pathlib import Path
import sys
from time import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integrations/ai-project'))
from ua_live import Session


class LiveSessionTests(unittest.TestCase):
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
            if event == 'status' and data.get('code') == 'no_draft':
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
