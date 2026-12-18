"""Verify the Whisper input contract without model weights or a microphone."""

import base64
import io
import json
from pathlib import Path
import sys
import tempfile
from threading import Event, Timer
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'model'))
from speech_runtime import MAX_INPUT, MIN_INPUT, PCM_RATE, WHISPER_RATE, Speech, SpeechAssetsError, SpeechInputError, serve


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


class LazyRecognitionTest(unittest.TestCase):
    def speech(self, folder, *, hears=True):
        speech = Speech.__new__(Speech)
        speech.np = np
        speech.asr = None
        speech.hears = hears
        speech.asr_path = Path(folder)
        return speech

    def test_the_recognizer_is_built_once_and_only_when_asked_for(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('model.bin', 'config.json', 'tokenizer.json'):
                (Path(folder) / name).write_bytes(b'x')
            speech = self.speech(folder)
            loader = Mock()
            with patch.dict(sys.modules, {'faster_whisper': SimpleNamespace(WhisperModel=loader)}):
                loader.assert_not_called()
                first = speech.listen()
                self.assertIs(speech.listen(), first)
            loader.assert_called_once()
            self.assertEqual(loader.call_args.kwargs['device'], 'cpu')
            self.assertTrue(loader.call_args.kwargs['local_files_only'])

    def test_missing_weights_and_a_speech_only_runtime_are_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(SpeechAssetsError):
                self.speech(folder).check_asr()
            with self.assertRaisesRegex(ValueError, 'STT is disabled'):
                self.speech(folder, hears=False).listen()
            with self.assertRaisesRegex(ValueError, 'STT is disabled'):
                self.speech(folder, hears=False).transcript(bytes(MIN_INPUT))

    def run_serve(self, model, requests, workers=1):
        with patch('sys.stdin', io.StringIO('\n'.join(map(json.dumps, requests)))), \
                patch('sys.stdout', io.StringIO()) as output:
            serve(model, workers)
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def warm_model(self):
        model = Speech.__new__(Speech)
        model.listen, model.synth = Mock(), Mock(return_value=b'pcm')
        return model

    def test_only_a_listening_warm_up_loads_recognition(self):
        model = self.warm_model()
        replies = self.run_serve(model, [{'operation': 'warm'}, {'operation': 'warm', 'listen': False}])
        self.assertEqual([reply['type'] for reply in replies], ['ready', 'warmed', 'warmed'])
        model.listen.assert_not_called()
        replies = self.run_serve(model, [{'operation': 'warm', 'listen': True}])
        self.assertEqual(replies[1]['type'], 'warmed')
        model.listen.assert_called_once()

    def test_a_warm_up_speaks_once_so_a_later_listening_one_only_loads_recognition(self):
        model = self.warm_model()
        replies = self.run_serve(model, [{'operation': 'warm'}, {'operation': 'warm', 'listen': True}, {'operation': 'warm'}])
        self.assertEqual([reply['type'] for reply in replies], ['ready', 'warmed', 'warmed', 'warmed'])
        self.assertTrue(all('error' not in reply for reply in replies))
        model.synth.assert_called_once_with('안녕하세요.')
        model.listen.assert_called_once()

    def test_a_warm_up_that_made_no_sound_is_reported_and_tried_again_next_time(self):
        model = self.warm_model()
        model.synth.return_value = b''
        self.assertEqual(self.run_serve(model, [{'operation': 'warm'}])[1], {'type': 'warmed', 'error': 'speech_warm'})
        model.synth.return_value = b'pcm'
        self.assertEqual(self.run_serve(model, [{'operation': 'warm'}])[1]['type'], 'warmed')
        self.assertEqual(model.synth.call_count, 2)

    def test_a_recognizer_that_cannot_load_fails_the_warm_up_with_a_distinct_code(self):
        model = self.warm_model()
        model.listen.side_effect = SpeechAssetsError('missing')
        self.assertEqual(self.run_serve(model, [{'operation': 'warm', 'listen': True}])[1],
                         {'type': 'warmed', 'error': 'speech_files'})
        model.listen.side_effect = ImportError('faster_whisper')
        self.assertEqual(self.run_serve(model, [{'operation': 'warm', 'listen': True}])[1],
                         {'type': 'warmed', 'error': 'speech_tools'})


class NumberedSynthesisTest(unittest.TestCase):
    def test_numbered_syntheses_overlap_and_unnumbered_requests_wait_for_them(self):
        release = Event()
        started = Event()
        model = Mock()

        def synth(text):
            if text == 'held':
                started.set()
                release.wait(10)
            return text.encode()

        model.synth.side_effect = synth
        model.transcript.return_value = 'done'
        encoded = base64.b64encode(bytes(MIN_INPUT)).decode('ascii')
        requests = [{'operation': 'tts', 'text': 'held', 'id': 7}, {'operation': 'tts', 'text': 'quick', 'id': 8},
                    {'operation': 'stt', 'pcm': encoded}]
        # The first synthesis stays in the model until the second has answered; only then is it released.
        Timer(.3, release.set).start()
        with patch('sys.stdin', io.StringIO('\n'.join(map(json.dumps, requests)))), \
                patch('sys.stdout', io.StringIO()) as output:
            serve(model, workers=2)
        replies = [json.loads(line) for line in output.getvalue().splitlines()]
        decoded = lambda reply: base64.b64decode(reply['text']) if 'id' in reply else reply['text']
        self.assertEqual([(reply.get('id'), decoded(reply)) for reply in replies[1:]],
                         [(8, b'quick'), (7, b'held'), (None, 'done')])

    def test_a_single_worker_answers_in_order_and_failures_keep_their_number(self):
        model = Mock()
        model.synth.side_effect = [RuntimeError('private text'), b'ok']
        with patch('sys.stdin', io.StringIO('\n'.join(map(json.dumps, [
                {'operation': 'tts', 'text': 'a', 'id': 3}, {'operation': 'tts', 'text': 'b'}])))), \
                patch('sys.stdout', io.StringIO()) as output:
            serve(model)
        self.assertEqual([json.loads(line) for line in output.getvalue().splitlines()][1:], [
            {'type': 'speech', 'error': 'speech_tts', 'id': 3},
            {'type': 'speech', 'text': base64.b64encode(b'ok').decode('ascii')},
        ])


if __name__ == '__main__':
    unittest.main()
