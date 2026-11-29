"""Resident Korean ASR/TTS worker; audio stays in memory and is never used for training."""

import argparse
import base64
import importlib.util
import json
from pathlib import Path
import re
import sys
from time import perf_counter

from fetch_runtime import PACKS, ROOT, checksum


PCM_RATE = 48_000
WHISPER_RATE = 16_000
PCM_FRAME_BYTES = 4  # Interleaved stereo, signed 16-bit little-endian.
MAX_INPUT = PCM_RATE * PCM_FRAME_BYTES * 12
MIN_INPUT = PCM_RATE * PCM_FRAME_BYTES * 28 // 100


class SpeechAssetsError(ValueError):
    pass


class SpeechInputError(ValueError):
    pass


class Speech:
    def __init__(self, root, *, tts_only=False, threads=2, asr_path=None):
        import numpy as np
        import onnxruntime as ort

        self.np = np
        self.asr = None
        if not tts_only:
            from faster_whisper import WhisperModel
            location = asr_path if asr_path is not None else root / 'whisper'
            if not all((location / name).is_file() for name in ('model.bin', 'config.json', 'tokenizer.json')):
                raise SpeechAssetsError('Whisper model is missing')
            self.asr = WhisperModel(str(location), device='cpu', compute_type='int8',
                                    local_files_only=True, cpu_threads=2, num_workers=1)
        home = root / 'canora'
        frontend = home / 'g2p_ko.py'
        if checksum(frontend) != PACKS['canora'][2]['g2p_ko.py']:
            raise SpeechAssetsError('Canora pronunciation asset does not match')
        spec = importlib.util.spec_from_file_location('newai_canora_g2p', frontend)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.g2p = module.KoreanG2P()
        self.vocab = json.loads((home / 'config.json').read_text(encoding='utf-8'))['vocab']
        self.voice = np.fromfile(home / 'voices/seoyeon.bin', dtype='<f4').reshape(510, 256)
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        weights = home / 'onnx/model_quantized.onnx'
        if not weights.is_file():
            raise SpeechAssetsError('Canora model is missing')
        self.tts = ort.InferenceSession(str(weights), options,
                                       providers=['CPUExecutionProvider'])

    def transcript(self, pcm):
        if self.asr is None:
            raise ValueError('STT is disabled')
        if len(pcm) > MAX_INPUT or len(pcm) % PCM_FRAME_BYTES:
            raise SpeechInputError('invalid PCM length')
        if len(pcm) < MIN_INPUT:
            return ''
        # Both callers already supply PCM. Pass waveform samples, not a WAV container,
        # so faster-whisper does not call the PyAV file decoder.
        np = self.np
        mono = np.frombuffer(pcm, dtype='<i2').reshape(-1, 2).mean(axis=1, dtype=np.float32) / 32768
        step = PCM_RATE // WHISPER_RATE
        # Low-pass before reducing the sample rate to avoid aliasing above 8 kHz.
        taps = np.arange(-48, 49)
        cutoff = .9 / step
        kernel = np.sinc(cutoff * taps) * np.hamming(taps.size)
        filtered = np.convolve(mono, (kernel / kernel.sum()).astype(np.float32), mode='same')
        audio = np.clip(filtered[::step], -1.0, 1.0)
        segments, _ = self.asr.transcribe(audio, language='ko', task='transcribe', beam_size=1,
                                           condition_on_previous_text=False, vad_filter=True,
                                           vad_parameters={'min_silence_duration_ms': 350})
        parts = [item.text.strip() for item in segments if item.no_speech_prob < .7 and item.avg_logprob > -1.35]
        return ' '.join(parts)[:800]

    def synth(self, text):
        np = self.np
        text = re.sub(r'[`*_#~]', '', text).strip()
        phonemes, _ = self.g2p(text[:200])
        ids = [self.vocab[p] for p in phonemes if p in self.vocab][:500]
        if not ids:
            return b''
        waveform = self.tts.run(None, {
            'input_ids': np.array([[0, *ids, 0]], dtype=np.int64),
            'style': self.voice[max(0, min(len(phonemes) - 1, 509))][None, :],
            'speed': np.ones(1, dtype=np.float32),
        })[0].reshape(-1)
        if not len(waveform) or not np.isfinite(waveform).all():
            return b''
        # Double the 24 kHz waveform by linear interpolation; Discord takes 48 kHz stereo.
        mono = np.empty(len(waveform) * 2, dtype=np.float32)
        mono[::2] = waveform
        mono[1:-1:2] = (waveform[:-1] + waveform[1:]) * .5
        mono[-1] = waveform[-1]
        samples = np.clip(mono * 32767, -32768, 32767).astype('<i2')
        return np.repeat(samples, 2).tobytes()


def show(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


def serve(model):
    show({'type': 'ready'})
    for line in sys.stdin:
        operation = None
        try:
            request = json.loads(line)
            operation = request.get('operation')
            if operation == 'stt':
                encoded = request.get('pcm')
                if not isinstance(encoded, str) or len(encoded) > MAX_INPUT * 4 // 3 + 4:
                    raise SpeechInputError('invalid PCM payload')
                try:
                    pcm = base64.b64decode(encoded, validate=True)
                except ValueError as error:
                    raise SpeechInputError('invalid PCM encoding') from error
                text = model.transcript(pcm)
                show({'type': 'speech', 'text': text})
            elif operation == 'tts' and isinstance(request['text'], str) and 1 <= len(request['text']) <= 200:
                pcm = model.synth(request['text'])
                show({'type': 'speech', 'text': base64.b64encode(pcm).decode('ascii')})
            elif operation == 'warm':
                started = perf_counter()
                if not model.synth('안녕하세요.'):
                    raise RuntimeError('empty warmup')
                show({'type': 'warmed', 'ms': round((perf_counter() - started) * 1000)})
            else:
                raise ValueError('invalid speech request')
        except SpeechInputError:
            show({'type': 'speech', 'error': 'speech_stt_audio'})
        except Exception:
            # Do not log utterances, transcripts or exception text that may contain them.
            code = {'warm': 'speech_warm', 'stt': 'speech_stt', 'tts': 'speech_tts'}.get(operation, 'speech_unavailable')
            show({'type': 'warmed' if operation == 'warm' else 'speech', 'error': code})


if __name__ == '__main__':
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--root', type=Path, default=ROOT)
    cli.add_argument('--tts-only', action='store_true')
    cli.add_argument('--threads', type=int, choices=(1, 2), default=2)
    args = cli.parse_args()
    try:
        model = Speech(args.root, tts_only=args.tts_only, threads=args.threads)
    except (FileNotFoundError, SpeechAssetsError):
        show({'type': 'ready', 'error': 'speech_files'})
        sys.exit(1)
    except ImportError:
        show({'type': 'ready', 'error': 'speech_tools'})
        sys.exit(1)
    except Exception:
        show({'type': 'ready', 'error': 'speech_load'})
        sys.exit(1)
    serve(model)
