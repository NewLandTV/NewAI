"""Verify the Whisper input contract without model weights or a microphone."""

import base64
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'model'))
from speech_runtime import MAX_INPUT, MIN_INPUT, PCM_RATE, WHISPER_RATE, Speech, SpeechInputError, serve


class WhisperPcmTest(unittest.TestCase):
    def setUp(self):
        self.speech = Speech.__new__(Speech)
        self.speech.np = np
        self.speech.asr = Mock()
        self.speech.asr.transcribe.return_value = ([
            SimpleNamespace(text=' 안녕하세요. ', no_speech_prob=.1, avg_logprob=-.3),
            SimpleNamespace(text='제외', no_speech_prob=.9, avg_logprob=-.3),
        ], None)

    def tone(self, hz):
        left = (16_384 * np.sin(2 * np.pi * hz * np.arange(PCM_RATE) / PCM_RATE)).astype('<i2')
        return np.column_stack((left, np.zeros_like(left))).astype('<i2').tobytes()

    def test_whisper_receives_normalized_16khz_mono_without_a_container(self):
        self.assertEqual(self.speech.transcript(self.tone(2_000)), '안녕하세요.')
        call = self.speech.asr.transcribe.call_args
        audio, = call.args
        self.assertEqual(audio.shape, (WHISPER_RATE,))
        self.assertEqual(audio.dtype, np.float32)
        self.assertTrue(audio.flags.c_contiguous)
        self.assertAlmostEqual(np.max(audio[100:-100]), .25, delta=.003)
        self.assertEqual(call.kwargs['language'], 'ko')
        self.assertTrue(call.kwargs['vad_filter'])

    def test_high_frequencies_are_suppressed_before_downsampling(self):
        self.speech.transcript(self.tone(12_000))
        audio, = self.speech.asr.transcribe.call_args.args
        self.assertLess(np.max(np.abs(audio[100:-100])), .003)

    def test_short_clip_and_malformed_frames_are_distinguished(self):
        self.assertEqual(self.speech.transcript(bytes(MIN_INPUT - 4)), '')
        for length in (MIN_INPUT + 1, MAX_INPUT + 4):
            with self.subTest(length=length), self.assertRaises(SpeechInputError):
                self.speech.transcript(bytes(length))
        self.speech.asr.transcribe.assert_not_called()

    def test_worker_returns_safe_codes_and_continues_after_errors(self):
        encoded = base64.b64encode(bytes(MIN_INPUT)).decode('ascii')
        self.speech.asr.transcribe.side_effect = RuntimeError('private exception details')
        commands = [{'operation': 'stt', 'pcm': pcm} for pcm in ('invalid!', encoded, '')]
        with patch('sys.stdin', io.StringIO('\n'.join(map(json.dumps, commands)))), \
                patch('sys.stdout', io.StringIO()) as output:
            serve(self.speech)
        self.assertEqual([json.loads(line) for line in output.getvalue().splitlines()], [
            {'type': 'ready'},
            {'type': 'speech', 'error': 'speech_stt_audio'},
            {'type': 'speech', 'error': 'speech_stt'},
            {'type': 'speech', 'text': ''},
        ])


if __name__ == '__main__':
    unittest.main()
