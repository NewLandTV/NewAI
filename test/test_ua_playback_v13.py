from pathlib import Path
import sys
from threading import Event
from time import monotonic
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integrations/ai-project'))
from ua_speech import PlaybackTimeline, Player, play_approved, speech_chunks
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

    def test_ffplay_ignores_startup_stats_but_separates_device_errors(self):
        player = Player('ffplay')
        player.observe = Mock()
        player.status_line('  nan    :  0.000 fd=   0 aq=    0KB')
        player.status_line('  -0.03 M-A:  0.000 fd=   0 aq=    4KB')
        player.status_line('   1.05 M-A:  0.000 fd=   0 aq=    0KB')
        self.assertEqual([item.args[0] for item in player.observe.call_args_list], [-.03, 1.05])
        self.assertFalse(player.audio_error)
        player.status_line('SDL_OpenAudio: No available audio device')
        self.assertTrue(player.audio_error)
