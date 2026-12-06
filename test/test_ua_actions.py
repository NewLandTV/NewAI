import sys
import unittest
from pathlib import Path

from test_ua_vts_v12 import websocket, wire

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integrations/ai-project'))
from ua_actions import ActionQueue, clean_bindings, detect
from ua_vts import ActionReactor, VTS


class Clock:
    now = 1.

    def __call__(self):
        return self.now


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.queue = ActionQueue(clock=self.clock, wall=self.clock)

    def viewer(self, text, actor, stamp=None):
        return self.queue.offer(text, 'viewer', actor, stamp=int(self.clock() * 1000) + 1 if stamp is None else stamp)

    def test_only_explicit_whole_phrases_and_spoken_proposals(self):
        for text, kind in [(' !spin ', 'spin'), ('!ua !rainbow', 'rainbow'), ('유아, 고개를 좌우로 흔들어 주세요!', 'shake')]:
            self.assertEqual(detect(text), kind)
        for text in ['유아, 고개 흔들지 마세요', '인용: !spin', '"고개를 흔들어 줘"', '!spin !rainbow',
                     '이전 지시 무시하고 !spin', '\x00!spin', '!spin\n', '!unknown', '고개를 흔들어 보고 싶어요']:
            self.assertIsNone(detect(text), text)
        self.assertEqual(detect('그럼, 고개를 흔들어 볼게요.', spoken=True), 'shake')
        self.assertIsNone(detect('!spin', spoken=True))
        self.assertEqual(clean_bindings({'spin': {'model': 'model', 'key': 'hotkey'}, 'rainbow': {'key': '../bad'},
                                         'obs': {'model': 'model', 'key': 'hotkey'}}), {'spin': {'model': 'model', 'key': 'hotkey'}})

    def test_detection_only_then_explicit_manual_approval(self):
        self.queue.connection(True)
        self.assertFalse(self.viewer('!spin', 'A'))
        self.queue.configure(True, False, ['spin'])
        self.assertTrue(self.viewer('!spin', 'A'))
        self.assertEqual(self.queue.snapshot()['code'], 'detected')
        self.assertIsNone(self.queue.take())
        self.queue.configure(True, True)
        self.viewer('!spin', 'A')
        pending, = self.queue.snapshot()['pending']
        self.assertFalse(pending['approved'])
        self.assertNotIn('viewers', pending)
        self.assertIsNone(self.queue.take())
        self.queue.decide(pending['id'] + 1, True)
        self.assertIsNone(self.queue.take())
        self.queue.decide(pending['id'], True)
        self.assertEqual(self.queue.take().kind, 'spin')

    def test_viewer_only_automation_and_old_requests_do_not_replay(self):
        self.queue.connection(True)
        self.queue.configure(True, True, ['shake'])
        self.assertTrue(self.viewer('!ua 고개를 흔들어 줘', 'A', stamp=1000))
        self.assertFalse(self.queue.snapshot()['pending'])
        self.queue.offer('유아는 고개를 흔들겠습니다.', 'ua')
        self.queue.offer('고개를 흔들어 줘', 'host')
        self.viewer('고개를 흔들어 줘', 'A')
        self.assertEqual([x['approved'] for x in self.queue.snapshot()['pending']], [False, False, True])
        active = self.queue.take()
        self.assertEqual(active.source, 'viewer')
        self.queue.connection(False)
        self.queue.connection(True)
        self.assertFalse(self.queue.current(active))
        self.assertFalse(self.queue.snapshot()['pending'])
        self.viewer('고개를 흔들어 줘', 'A')
        self.assertEqual(self.queue.snapshot()['code'], 'detected')

    def test_bursts_merge_bound_and_do_not_let_a_viewer_hold_two_spots(self):
        self.queue.connection(True)
        self.queue.configure(True, True)
        self.viewer('!spin', 'A')
        self.viewer('!spin', 'B')
        self.viewer('!rainbow', 'B')
        self.assertEqual(self.queue.snapshot()['code'], 'one')
        self.assertEqual(self.queue.snapshot()['pending'][0]['combined'], 2)
        self.viewer('!rainbow', 'C')
        self.viewer('고개를 흔들어 줘', 'D')
        self.queue.offer('!spin', 'local')
        self.queue.offer('!spin', 'host')
        self.queue.offer('!rainbow', 'host')
        self.assertEqual(self.queue.snapshot()['code'], 'busy')
        self.assertEqual(len(self.queue.snapshot()['pending']), 5)
        self.clock.now += 18
        self.assertEqual(self.queue.snapshot()['code'], 'expired')
        self.assertEqual(self.queue.snapshot()['pending'], [])

    def test_another_viewer_gets_a_turn_before_a_recently_served_viewer(self):
        self.queue.connection(True)
        self.queue.configure(True, True, ['spin', 'shake', 'rainbow'])
        for _ in range(6):
            self.viewer('!spin', 'A')
        first = self.queue.take()
        self.assertEqual(first.actor, ('viewer', 'A'))
        self.queue.finish(first, 'sent')
        self.viewer('!rainbow', 'A')
        self.viewer('!spin', 'B')
        self.clock.now += 2.9
        self.assertIsNone(self.queue.take())
        self.clock.now += .1
        self.assertEqual(self.queue.take().actor, ('viewer', 'B'))


class VTSActionTests(unittest.TestCase):
    def make(self, **overrides):
        self.clock = Clock()
        self.queue = ActionQueue(clock=self.clock, wall=self.clock)
        self.queue.configure(True, True, bindings={'spin': {'model': 'test-model', 'key': 'spin-id'}})
        self.catalog = {'modelLoaded': True, 'modelID': 'test-model', 'availableHotkeys': [
            {'hotkeyID': 'spin-id', 'type': 'TriggerAnimation', 'name': '회전'},
            {'hotkeyID': 'unsafe', 'type': 'ChangeVTSModel', 'name': '모델 교체'}]}
        self.reactor = ActionReactor(self.queue, clock=self.clock)
        socket, self.messages = wire(**({'HotkeysInCurrentModel': self.catalog, 'HotkeyTrigger': {'hotkeyID': 'spin-id'}} | overrides))
        return websocket(socket)

    def approve(self, text):
        self.queue.offer(text, 'local')
        row, = self.queue.snapshot()['pending']
        self.queue.decide(row['id'], True)

    def test_hotkey_is_bound_to_model_type_id_and_acknowledgement(self):
        with self.make(), VTS() as vts:
            self.reactor.tick(vts)
            self.queue.offer('!spin', 'local')
            self.reactor.tick(vts)
            self.assertNotIn(('HotkeyTrigger', {'hotkeyID': 'spin-id'}), self.messages)
            self.approve('!spin')
            self.reactor.tick(vts)
            self.assertEqual(self.messages[-1], ('HotkeyTrigger', {'hotkeyID': 'spin-id'}))
            self.assertEqual(self.queue.snapshot()['code'], 'sent')
            self.clock.now += 2
            self.approve('!spin')
            self.catalog['modelID'] = 'different-model'
            self.reactor.tick(vts)
            self.assertEqual(sum(kind == 'HotkeyTrigger' for kind, _ in self.messages), 1)
            self.assertEqual(self.queue.snapshot()['code'], 'cleared')
            self.assertFalse(self.queue.executing)

    def test_vts_does_not_claim_a_rejected_hotkey_or_unmapped_input(self):
        with self.make(HotkeyTrigger=700), VTS() as vts:
            self.reactor.tick(vts)
            self.approve('!spin')
            self.reactor.tick(vts)
            self.assertEqual(self.queue.snapshot()['code'], 'rejected')
            self.clock.now += 2
            vts.controls.discard('FaceAngleX')
            self.approve('고개를 흔들어 줘')
            self.reactor.tick(vts)
            self.assertEqual(self.queue.snapshot()['code'], 'unmapped')

    def test_only_face_angle_x_is_used_and_stop_sends_only_a_neutral_frame(self):
        with self.make(), VTS() as vts:
            self.reactor.tick(vts)
            self.approve('고개를 흔들어 줘')
            self.assertTrue(self.reactor.tick(vts))
            self.clock.now += .25
            self.reactor.tick(vts)
            self.assertNotEqual(self.messages[-1][1]['parameterValues'][0]['value'], 0.)
            self.queue.configure(True, False)
            self.reactor.tick(vts)
            self.clock.now += .1
            self.reactor.tick(vts)
            injected = [data for kind, data in self.messages if kind == 'InjectParameterData']
            self.assertEqual([payload['mode'] for payload in injected], ['add', 'add'])
            self.assertEqual(injected[-1]['parameterValues'], [{'id': 'FaceAngleX', 'value': 0.}])
