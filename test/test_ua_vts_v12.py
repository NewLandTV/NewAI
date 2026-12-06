import json
from pathlib import Path
import struct
import sys
from threading import Event
from time import sleep
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'integrations/ai-project'))

from ua_vts import API, Motion, PlaybackEnvelope, VTS, VTSIssue, pose


def wire(*, on_request=None, **overrides):
    socket = Mock()
    requests = []
    responses = {
        'APIState': {'active': True}, 'AuthenticationToken': {'authenticationToken': 'test-token'},
        'Authentication': {'authenticated': True}, 'InjectParameterData': {},
        'InputParameterList': {'modelLoaded': True, 'defaultParameters': [
            {'name': n} for n in ('MouthOpen', 'EyeLeftX', 'FaceAngleX', 'MouthSmile')]},
        'Live2DParameterList': {'modelLoaded': True, 'parameters': [{'name': 'ParamMouthOpenY'}]},
        **overrides,
    }
    inbox = []

    def send(payload):
        item = json.loads(payload)
        kind = item['messageType'].removesuffix('Request')
        requests.append((kind, item['data']))
        if on_request is not None:
            on_request(kind, item['data'])
        if kind == 'APIState':
            inbox.append(json.dumps({**API, 'requestID': 'not-this-request', 'messageType': 'Event', 'data': {}}))
        response = responses[kind]
        if isinstance(response, int):
            kind = 'APIError'
            response = {'errorID': response, 'message': 'must not be logged'}
        else:
            kind += 'Response'
        inbox.append(json.dumps({**API, 'requestID': item['requestID'], 'messageType': kind,
                                 'data': response}) if response is not None else '')

    socket.send.side_effect = send
    socket.recv.side_effect = lambda: inbox.pop(0)
    return socket, requests


def websocket(*sockets, error=None):
    return patch.dict('sys.modules', websocket=SimpleNamespace(
        create_connection=Mock(side_effect=error or sockets), WebSocketException=OSError,
        WebSocketTimeoutException=TimeoutError, WebSocketBadStatusException=BadHandshake))


class BadHandshake(OSError):
    pass


class ProtocolTests(unittest.TestCase):
    def test_read_only_check_distinguishes_inputs_and_model_outputs(self):
        sock, messages = wire()
        with websocket(sock), VTS() as vts:
            self.assertEqual(vts.controls, {'MouthOpen', 'EyeLeftX', 'FaceAngleX'})
            summary = vts.check_mapping()
        self.assertIn('시선 입력 1/4개', summary)
        self.assertIn('ParamMouthOpenY', summary)
        self.assertEqual([kind for kind, _ in messages], ['APIState', 'AuthenticationToken', 'Authentication',
                         'InputParameterList', 'Live2DParameterList'])
        sock.close.assert_called_once()

    def test_distinct_socket_api_permission_model_and_input_failures(self):
        for args, code, error_id in (({'APIState': {'active': False}}, 'vts_api_off', None),
                ({'AuthenticationToken': 50}, 'vts_auth', 50), ({'AuthenticationToken': 51}, 'vts_auth_pending', 51),
                ({'Authentication': {'authenticated': False}}, 'vts_auth', None),
                ({'InputParameterList': {'modelLoaded': False}}, 'vts_no_model', None),
                ({'InputParameterList': {'modelLoaded': True, 'defaultParameters': []}}, 'vts_missing_input', None),
                ({'InputParameterList': {}}, 'vts_protocol', None),
                ({'InputParameterList': None}, 'vts_disconnected', None)):
            with self.subTest(code=code, error_id=error_id):
                sock, _ = wire(**args)
                with self.assertRaises(VTSIssue) as raised, websocket(sock), VTS():
                    pass
                self.assertEqual((raised.exception.code, raised.exception.error_id), (code, error_id))
                self.assertNotIn('must not be logged', str(raised.exception))
                sock.close.assert_called_once()
        with self.assertRaises(VTSIssue) as connection, websocket(error=ConnectionRefusedError()), VTS():
            pass
        self.assertEqual(connection.exception.code, 'vts_offline')
        with self.assertRaises(VTSIssue) as handshake, websocket(error=BadHandshake()), VTS():
            pass
        self.assertEqual(handshake.exception.code, 'vts_protocol')
        with self.assertRaises(VTSIssue) as invalid, websocket(), VTS(0):
            pass
        self.assertEqual(invalid.exception.code, 'vts_port')

    def test_missing_parameter_and_plugin_conflict_response(self):
        for id_, error in ((453, 'vts_missing_input'), (454, 'vts_conflict')):
            sock, _ = wire(InjectParameterData=id_)
            with websocket(sock), VTS() as vts, self.assertRaises(VTSIssue) as raised:
                vts.inject({'MouthOpen': .5}, mode='set')
            self.assertEqual((raised.exception.code, raised.exception.error_id), (error, id_))

    def test_isolated_per_motion_test_only_sends_its_own_advertised_inputs(self):
        for group, mode, control in (('mouth', 'set', 'MouthOpen'), ('gaze', 'add', 'EyeLeftX'),
                                     ('head', 'add', 'FaceAngleX')):
            sock, requests = wire()
            with websocket(sock), VTS() as vts:
                with patch.object(vts, 'inject', return_value=True) as inject, \
                        patch('ua_vts.monotonic', side_effect=range(100)), patch('ua_vts.sleep'):
                    vts.test_motion(group)
                self.assertTrue(inject.called)
                controls = set().union(*(params for (params,), _kw in inject.call_args_list)) & vts.controls
                self.assertEqual(controls, {control})
                self.assertTrue(all(kw['mode'] == mode for _args, kw in inject.call_args_list))
                vts.inject({name: .3 for name in ('MouthOpen', 'not-real')}, mode='set')
                _, payload = requests[-1]
                self.assertEqual(payload, {'mode': 'set', 'parameterValues': [{'id': 'MouthOpen', 'value': .3}]})


class MotionTests(unittest.TestCase):
    frame = struct.pack('<hh', 5300, -5300) * 2400

    def test_pcm_tail_gap_and_stale_samples(self):
        envelope = PlaybackEnvelope(.05)
        with patch('ua_vts.monotonic', return_value=3):
            envelope.queue(self.frame * 2)
        self.assertEqual(envelope.sample(3.001), 1.)
        self.assertEqual(envelope.sample(3.061), 1.)  # Do not lose the last audible block.
        self.assertIsNone(envelope.sample(3.12))
        with patch('ua_vts.monotonic', return_value=4):
            envelope.queue(self.frame * 2)
        self.assertIsNone(envelope.sample(5))
        envelope.clear()
        self.assertEqual(len(envelope.levels), 0)

    def test_idle_has_different_poses_and_is_smaller_while_speaking(self):
        idle = [pose(2.4 + 4.8 * slot, 1., False) for slot in range(5)]
        self.assertEqual(len({tuple(values.values()) for values in idle}), 5)
        self.assertGreater(idle[0]['EyeLeftX'], 0)
        self.assertLess(idle[2]['EyeRightX'], 0)
        self.assertAlmostEqual(pose(2.4, 1., True)['FaceAngleX'], idle[0]['FaceAngleX'] * .24)
        self.assertTrue(all(value == 0 for value in pose(2.4, 0., False).values()))

    def test_disconnect_reconnect_uses_token_in_memory_and_stops_sending(self):
        first, first_log = wire(InjectParameterData=None)
        second, second_log = wire()
        recovered = Event()
        notice = Mock(side_effect=lambda code, _id: recovered.set() if code == 'vts_motion' else None)
        with websocket(first, second), Motion(notice=notice) as motion:
            self.assertTrue(recovered.wait(timeout=4))
            self.assertIn(call('vts_disconnected', None), notice.call_args_list)
            self.assertIn(call('vts_motion', None), notice.call_args_list)
            self.assertIn(('AuthenticationToken', {'pluginName': 'NewAI U.A. Motion', 'pluginDeveloper': 'NewLandTV'}),
                          first_log)
            self.assertNotIn('AuthenticationToken', [kind for kind, _ in second_log])
        last = len(second_log)
        sleep(.12)
        self.assertEqual(len(second_log), last)
        self.assertFalse(motion.thread.is_alive())
        first.close.assert_called_once()
        second.close.assert_called_once()

    def test_speech_moves_mouth_then_closes_and_leaves_idle_active(self):
        ready = Event()
        opened, closed, idle_after_close = Event(), Event(), Event()

        def observe(kind, data):
            if kind != 'InjectParameterData':
                return
            if data['mode'] == 'add' and closed.is_set():
                idle_after_close.set()
            elif data['mode'] == 'set':
                mouth = next((p['value'] for p in data['parameterValues'] if p['id'] == 'MouthOpen'), None)
                if mouth is not None and mouth > 0:
                    opened.set()
                elif mouth == 0 and opened.is_set():
                    closed.set()

        sock, messages = wire(on_request=observe)
        with websocket(sock), Motion(notice=lambda code, _: ready.set() if code == 'vts_motion' else None) as motion:
            self.assertTrue(ready.wait(timeout=2))
            with motion.speech() as track:
                track.queue(self.frame * 20)  # One second; discard the rest once the mouth opens.
                self.assertTrue(opened.wait(timeout=2), 'speech did not open the mouth')
            self.assertTrue(closed.wait(timeout=2), 'the mouth did not close after speech')
            self.assertTrue(idle_after_close.wait(timeout=2), 'no idle pose was sent after the mouth closed')
        writes = [data for kind, data in messages if kind == 'InjectParameterData']
        mouths = [p['value'] for data in writes if data['mode'] == 'set'
                  for p in data['parameterValues'] if p['id'] == 'MouthOpen']
        self.assertEqual(mouths[-1], 0.)
        self.assertEqual(writes[-1]['mode'], 'add')
        for data in writes:
            if data['mode'] == 'add':
                self.assertNotIn('MouthOpen', [param['id'] for param in data['parameterValues']])
