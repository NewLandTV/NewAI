import os
from pathlib import Path
import sys
from threading import Event, Thread
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integrations/ai-project'))
from ua_broadcast import present
from ua_obs import LocalOBS
from ua_speech import BYTES_PER_SECOND, BufferedCaptionClock, PlaybackTimeline, Player, play_approved, speech_chunks
from ua_vts import PlaybackEnvelope


ANSWER = '안녕하세요, 유아예요. 랜턴 하나만 달아 볼게요.'
FIRST, SECOND = speech_chunks(ANSWER)
PCM = b'\x00\x09\x00\x09' * 48_000


class PlaybackTests(unittest.TestCase):
    def test_feeding_ahead_is_not_playing_and_captions_progress_on_the_clock(self):
        shown, wrote = [], Event()
        motion = PlaybackEnvelope(.05)

        def caption(text):
            shown.append(text)
            wrote.set()

        clock = PlaybackTimeline(caption, motion)
        try:
            clock.add(FIRST, PCM)
            clock.add(SECOND, PCM)
            clock.observe(-.10)
            self.assertEqual(shown, [])
            clock.observe(0.)
            self.assertTrue(wrote.wait(1))
            self.assertEqual(shown, [FIRST[0]])
            clock.observe(.5)
            self.assertTrue(motion.sample(monotonic()) > 0)
        finally:
            clock.close(finish=True)
        self.assertEqual(shown[-1], ANSWER)
        self.assertTrue(all(right.startswith(left) for left, right in zip(shown, shown[1:])))
        self.assertIsNone(motion.sample(monotonic()))

    def test_starved_clock_cannot_unlock_next_caption_before_resuming(self):
        caption = Mock()
        clock = PlaybackTimeline(caption, None)
        clock.captions.offer = Mock()
        try:
            clock.add(FIRST, PCM)
            clock.observe(1.35)
            clock.add(SECOND, PCM)
            clock.observe(1.40)
            self.assertEqual(''.join(clock.captions.offer.call_args.args[0]), FIRST)
            clock.observe(1.05)
            clock.observe(1.35)
            self.assertTrue(''.join(clock.captions.offer.call_args.args[0]).startswith(FIRST + ' ' + SECOND[0]))
        finally:
            clock.close(finish=False)

    def test_cancellation_does_not_complete_caption_or_release_late_pcm(self):
        second_started, release, wrote = Event(), Event(), Event()
        shown = []
        player = Mock()

        def prefetch(text):
            self.assertEqual(text, SECOND)
            second_started.set()
            release.wait(2)
            return PCM

        def synth(text):
            self.assertEqual(text, FIRST)
            self.assertTrue(second_started.wait(1))
            return PCM

        def first_write(pcm):
            player.observe(0.)
            self.assertTrue(wrote.wait(1))
            raise KeyboardInterrupt

        def caption(text):
            shown.append(text)
            wrote.set()

        player.write.side_effect = first_write
        try:
            with self.assertRaises(KeyboardInterrupt):
                play_approved(ANSWER, synth, player, parallel=prefetch, caption=caption)
        finally:
            release.set()
        player.write.assert_called_once_with(PCM)
        player.finish.assert_not_called()
        player.stop.assert_called_once()
        self.assertEqual(shown, [FIRST[0]])

    def test_caption_failure_does_not_abort_audio(self):
        player = Mock()
        player.write.side_effect = lambda pcm: player.observe(0.)
        with self.assertRaisesRegex(RuntimeError, '음성 재생은 마쳤어요'):
            play_approved(ANSWER, lambda part: PCM, player, caption=Mock(side_effect=TimeoutError))
        self.assertEqual(player.write.call_count, 2)
        player.finish.assert_called_once()

    def test_quiet_player_updates_answer_text_during_an_approved_live_turn(self):
        class QuietPlayer(Player):
            ended = None

            def command(self):
                return [sys.executable, '-c', 'import sys, time; sys.stdin.buffer.read(); time.sleep(1.15)']

            def finish(self):
                super().finish()
                self.ended = monotonic()

        player = QuietPlayer('ffplay')
        obs = LocalOBS(4455, '', 'Answer Text')
        updates = []
        obs.request = lambda kind, payload, *, timeout: updates.append((monotonic(), kind, payload))
        bridge = Mock()
        bridge.get_response.return_value = [FIRST]
        bridge.read_aloud.side_effect = lambda text, **options: play_approved(text, lambda _: PCM, player, **options)

        self.assertFalse(present(bridge, obs, '질문', lambda _: False, voice=True))
        self.assertEqual(updates, [])
        self.assertIsNone(player.proc)
        self.assertTrue(present(bridge, obs, '질문', lambda _: True, voice=True))
        self.assertTrue(all(kind == 'SetInputSettings' and payload['inputName'] == 'Answer Text'
                            for _, kind, payload in updates))
        partial = [payload['inputSettings']['text'] for at, _, payload in updates
                   if at < player.ended and payload['inputSettings']['text'] != FIRST]
        self.assertGreaterEqual(len(partial), 2)
        self.assertTrue(all(FIRST.startswith(prefix) for prefix in partial))
        self.assertEqual(updates[-1][2]['inputSettings']['text'], FIRST)
        self.assertFalse(player.clock_thread.is_alive())

    def test_estimated_clock_cannot_overtake_the_audio_handoff(self):
        clock = BufferedCaptionClock()
        self.assertIsNone(clock.advance(99.))
        clock.deliver(BYTES_PER_SECOND, 100.)
        self.assertIsNone(clock.advance(100.15))
        self.assertAlmostEqual(clock.advance(100.5), .25)
        self.assertLess(clock.advance(103.), 1.)
        self.assertLess(clock.advance(105.), 1.)
        clock.deliver(BYTES_PER_SECOND, 105.)
        self.assertIsNone(clock.advance(105.05))
        self.assertAlmostEqual(clock.advance(105.28), 1.2, places=3)

    def test_estimate_drives_only_captions_not_mouth_motion(self):
        motion = Mock()
        clock = PlaybackTimeline(lambda _: None, motion)
        try:
            clock.add(FIRST, PCM)
            clock.estimate(.3)
            motion.follow.assert_not_called()
            self.assertFalse(clock.saw_clock)
            clock.observe(.4)
            motion.follow.assert_called_once()
            self.assertTrue(clock.saw_clock)
        finally:
            clock.close(finish=False)

    def test_ffplay_cr_status_reaches_the_timeline_before_the_next_byte(self):
        read_fd, write_fd = os.pipe()
        player = Player('ffplay')
        player.proc = SimpleNamespace(stderr=os.fdopen(read_fd, 'rb'))
        tick = Event()
        player.observe = Mock(side_effect=lambda _: tick.set())
        reader = Thread(target=player.read_status, daemon=True)
        reader.start()
        try:
            with os.fdopen(write_fd, 'wb', buffering=0) as writer:
                writer.write(b'   0.21 M-A:  0.000 fd=   0 aq=   7KB\r')
                self.assertTrue(tick.wait(2), 'a standalone CR must end this clock record')
                self.assertTrue(player.stop_estimate.is_set())
        finally:
            reader.join(timeout=2)
        player.observe.assert_called_once_with(.21)

    def test_ffplay_ignores_startup_stats_but_separates_device_errors(self):
        player = Player('ffplay')
        player.observe = Mock()
        player.status_line('  nan    :  0.000 fd=   0 aq=    0KB')
        player.status_line('  -1.#IND    :  0.000 fd=   0 aq=    0KB')
        player.status_line('  -0.03 M-A:  0.000 fd=   0 aq=    4KB')
        player.status_line('   1,05 M-A:  0,000 fd=   0 aq=    0KB')
        self.assertEqual([item.args[0] for item in player.observe.call_args_list], [-.03, 1.05])
        self.assertFalse(player.audio_error)
        player.status_line('SDL_OpenAudio: No available audio device')
        self.assertTrue(player.audio_error)
