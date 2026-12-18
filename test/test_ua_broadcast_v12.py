from io import StringIO
from pathlib import Path
from subprocess import CalledProcessError
import sys
import unittest
from unittest.mock import ANY, Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'integrations/ai-project'))

from newai_ua_bridge import NewAIUABridge
from ua_broadcast import follow, main, present_auto
from ua_moderation import permits


class FilterTests(unittest.TestCase):
    def test_clean_and_obfuscated_output(self):
        for allowed in ('반가워요. 랜턴을 달아 볼게요.', '시발점부터 확인해요.', '빗방울이 떨어져요.',
                        '새끼 고양이예요.', 'Class and Scunthorpe are both words.', '안녕하세요! 05번이에요.'):
            with self.subTest(allowed=allowed):
                self.assertTrue(permits(allowed, voice=True))
        for blocked in ('씨발', '씨   . 발', '시\u200b발', 'ㅆ ㅣ ㅂ ㅏ ㄹ', '시바ㄹ', 'ㅅ 1 발', 'ㅅ.ㅂ',
                        '병\u2060신', '개-새.끼', 'f.u.c.k!', 'ＦＵＣＫ', 'b1tch', 'ѕhіt', '꺼 져', '  '):
            with self.subTest(blocked=blocked):
                self.assertFalse(permits(blocked, voice=True))

    def test_what_the_tts_hears_is_checked_too(self):
        text = '씨 https://example.invalid/link 발'
        self.assertTrue(permits(text))
        self.assertFalse(permits(text, voice=True))


class AutoOutputTests(unittest.TestCase):
    def setUp(self):
        self.bridge, self.obs, self.notice = Mock(), Mock(), Mock()
        self.bridge.broadcast_candidate.return_value = ['응원해 줘서 고마워요.']

    def send(self):
        return present_auto(self.bridge, self.obs, '질문', voice=True, notice=self.notice)

    def assert_silent(self):
        self.obs.update_obs_text.assert_not_called()
        self.obs.update_caption.assert_not_called()
        self.bridge.read_aloud.assert_not_called()

    def test_auto_passes_same_clean_text_to_both_output_channels(self):
        self.bridge.broadcast_candidate.return_value = ['반가워요.\x1b\u202e']
        self.bridge.read_aloud.side_effect = lambda _, *, caption, **kwargs: caption('반가워요.')
        with patch('builtins.input', side_effect=AssertionError('operator prompt')):
            self.assertTrue(self.send())
        self.bridge.broadcast_candidate.assert_called_once_with('질문', retry=False)
        self.obs.update_obs_text.assert_not_called()
        self.obs.update_caption.assert_called_once_with('반가워요.')
        self.bridge.read_aloud.assert_called_once_with('반가워요.', motion=None, caption=self.obs.update_caption, approved_at=ANY)
        self.notice.assert_called_once_with('auto_sent')

    def test_blocked_draft_is_not_sent_and_clean_regeneration_can_pass(self):
        self.bridge.broadcast_candidate.side_effect = [['시·발'], ['다른 질문을 부탁해요.']]
        self.assertTrue(self.send())
        self.assertEqual(self.bridge.broadcast_candidate.call_args_list, [call('질문', retry=False), call('질문', retry=True)])
        self.assertEqual(self.notice.call_args_list, [call('auto_retry'), call('auto_sent')])
        self.obs.update_obs_text.assert_not_called()
        self.obs.update_caption.assert_not_called()
        self.bridge.read_aloud.assert_called_once_with('다른 질문을 부탁해요.', motion=None, caption=self.obs.update_caption, approved_at=ANY)

    def test_second_block_and_empty_stay_silent(self):
        self.bridge.broadcast_candidate.side_effect = [[''], ['멀쩡한 첫 문장이에요. ', '개 새 끼']]
        self.assertFalse(self.send())
        self.assert_silent()
        self.assertEqual(self.notice.call_args_list, [call('auto_retry'), call('auto_blocked')])

    def test_filter_failure_on_either_attempt_stays_silent(self):
        for decisions, events in (([ValueError('private failure')], ['auto_filter_error']),
                                  ([False, RuntimeError('private failure')], ['auto_retry', 'auto_filter_error']),
                                  ([None, 'yes'], ['auto_retry', 'auto_blocked'])):
            self.notice.reset_mock()
            with patch('ua_broadcast.permits', side_effect=decisions):
                self.assertFalse(self.send())
            self.assert_silent()
            self.assertEqual(self.notice.call_args_list, [call(event) for event in events])

    def test_generation_error_is_not_logged_or_emitted(self):
        self.bridge.broadcast_candidate.side_effect = CalledProcessError(1, 'private-value')
        self.assertFalse(self.send())
        self.assert_silent()
        self.notice.assert_called_once_with('auto_generation_error')

    def test_interrupt_can_stop_pending_regeneration_before_either_output(self):
        self.bridge.broadcast_candidate.side_effect = [['씨발'], KeyboardInterrupt]
        with self.assertRaises(KeyboardInterrupt):
            self.send()
        self.assert_silent()
        self.notice.assert_called_once_with('auto_retry')

    def test_live_auto_ignores_history_unstamped_and_replayed_messages(self):
        chat = Mock()
        chat.is_alive.side_effect = [True, True, False]
        chat.get.return_value.sync_items.side_effect = [
            [Mock(message='!ua 새 질문', timestamp=10002), Mock(message='!ua 예전 질문', timestamp=9999),
             Mock(message='!ua 타임스탬프 없음', timestamp=None)],
            [Mock(message='!ua 중복 수신', timestamp=10002)],
        ]
        with patch('ua_broadcast.time', return_value=10), patch('ua_broadcast.sleep'), patch('builtins.print'):
            follow(chat, self.bridge, self.obs, True, automatic=True)
        self.bridge.broadcast_candidate.assert_called_once_with('새 질문', retry=False)
        self.obs.update_obs_text.assert_not_called()
        self.obs.update_caption.assert_not_called()
        self.bridge.read_aloud.assert_called_once()

    def test_auto_without_live_video_and_output_exits_before_connecting(self):
        for flags in (['--obs', '--auto'], ['--video-id', 'abcdefghijk', '--auto']):
            with patch.object(sys, 'argv', ['relay', *flags]), patch('sys.stderr', new_callable=StringIO):
                with self.assertRaises(SystemExit) as error:
                    main()
            self.assertEqual(error.exception.code, 2)

    def test_bridge_uses_broadcast_style_without_saving_any_draft(self):
        bridge = NewAIUABridge(root=ROOT, rehearsal=True)
        bridge.worker = Mock()
        bridge.worker.exchange.return_value = '방송용 답변이에요.'
        bridge.history.append({'user': '보존할 질문', 'assistant': '사적인 리허설 답'})
        for retry in (False, True):
            self.assertEqual(list(bridge.broadcast_candidate('방송 질문', retry=retry)), ['방송용 답변이에요.'])
            self.assertEqual(bridge.worker.exchange.call_args.args[0], {'prompt': '방송 질문', 'history': [],
                             'voice': False, 'broadcast': 'retry' if retry else 'first'})
        self.assertEqual(len(bridge.history), 1)

    def relay(self, flags, *, listening_error=None):
        bridge = Mock()
        bridge.prepare_model.return_value = {}
        if listening_error:
            bridge.prepare_listening.side_effect = RuntimeError(listening_error)
        with patch.object(sys, 'argv', ['relay', *flags]), patch.dict('os.environ', {'NEWAI_SERVICE_TICKET': 'ticket'}), \
                patch('ua_broadcast.NewAIUABridge') as factory, patch('ua_broadcast.director') as director, \
                patch('sys.stdout', new_callable=StringIO) as shown:
            factory.return_value.__enter__.return_value = bridge
            main()
        return bridge, director, shown.getvalue()

    def test_a_chosen_microphone_loads_recognition_at_startup_and_a_failure_does_not_stop_the_relay(self):
        bridge, director, shown = self.relay(['--mic-device', 'Microphone (USB)'])
        bridge.prepare_listening.assert_called_once_with()
        director.assert_called_once()
        self.assertIn('/mic', shown)

        bridge, director, shown = self.relay(['--mic-device', 'Microphone (USB)'], listening_error='음성 도구를 확인해 주세요.')
        director.assert_called_once()
        self.assertIn('미리 준비하지 못했어요', shown)
        self.assertIn('음성 도구를 확인해 주세요.', shown)

        bridge, director, _ = self.relay(['--director'])
        bridge.prepare_listening.assert_not_called()
        director.assert_called_once()

    def test_listening_is_prepared_only_through_the_shared_connection_and_with_the_listen_flag(self):
        with patch.dict('os.environ', {'NEWAI_SERVICE_TICKET': ''}):
            bridge = NewAIUABridge(root=ROOT)
        self.assertIsNone(bridge.shared)
        bridge.prepare_listening()
        bridge.shared = Mock()
        bridge.prepare_listening()
        bridge.shared.request.assert_called_once_with('warm', listen=True)
