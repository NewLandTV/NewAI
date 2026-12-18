"""Resident Korean ASR/TTS worker; audio stays in memory and is never used for training."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, wait
import importlib.util
import json
from pathlib import Path
import re
import sys
from threading import Lock
from time import perf_counter

from fetch_runtime import PACKS, ROOT, checksum
from pcm_core import waveform_pcm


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
    asr = None
    hears = True
    warmed = False

    def __init__(self, root, *, tts_only=False, threads=2, asr_path=None, on_demand=False):
        import numpy as np
        import onnxruntime as ort

        self.np = np
        self.asr = None
        self.hears = not tts_only
        self.asr_path = asr_path if asr_path is not None else root / 'whisper'
        self.pronounce = Lock()
        if self.hears:
            # A missing tool or file is reported at startup; only the weights wait until a caller listens.
            if on_demand:
                if importlib.util.find_spec('faster_whisper') is None:
                    raise ImportError('faster_whisper')
                self.check_asr()
            else:
                self.listen()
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

    def check_asr(self):
        if not all((self.asr_path / name).is_file() for name in ('model.bin', 'config.json', 'tokenizer.json')):
            raise SpeechAssetsError('Whisper model is missing')

    def listen(self):
        if self.asr is None:
            if not self.hears:
                raise ValueError('STT is disabled')
            from faster_whisper import WhisperModel
            self.check_asr()
            self.asr = WhisperModel(str(self.asr_path), device='cpu', compute_type='int8',
                                    local_files_only=True, cpu_threads=2, num_workers=1)
        return self.asr

    def warm(self, listen=False):
        """Load recognition when asked to, and speak one short sentence the first time only."""
        if listen:
            self.listen()
        if not self.warmed:
            if not self.synth('안녕하세요.'):
                raise RuntimeError('empty warmup')
            self.warmed = True

    def transcript(self, pcm):
        if not self.hears:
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
        segments, _ = self.listen().transcribe(audio, language='ko', task='transcribe', beam_size=1,
                                           condition_on_previous_text=False, vad_filter=True,
                                           vad_parameters={'min_silence_duration_ms': 350})
        parts = [item.text.strip() for item in segments if item.no_speech_prob < .7 and item.avg_logprob > -1.35]
        return ' '.join(parts)[:800]

    def synth(self, text):
        np = self.np
        text = re.sub(r'[`*_#~]', '', text).strip()
        with self.pronounce:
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
        return waveform_pcm(waveform, np)


output = Lock()


def show(value):
    with output:
        print(json.dumps(value, ensure_ascii=False), flush=True)


def reply(model, request):
    operation = None
    try:
        operation = request.get('operation')
        if operation == 'stt':
            encoded = request.get('pcm')
            if not isinstance(encoded, str) or len(encoded) > MAX_INPUT * 4 // 3 + 4:
                raise SpeechInputError('invalid PCM payload')
            try:
                pcm = base64.b64decode(encoded, validate=True)
            except ValueError as error:
                raise SpeechInputError('invalid PCM encoding') from error
            return {'type': 'speech', 'text': model.transcript(pcm)}
        if operation == 'tts' and isinstance(request['text'], str) and 1 <= len(request['text']) <= 200:
            pcm = model.synth(request['text'])
            return {'type': 'speech', 'text': base64.b64encode(pcm).decode('ascii')}
        if operation == 'warm':
            started = perf_counter()
            model.warm(request.get('listen') is True)
            return {'type': 'warmed', 'ms': round((perf_counter() - started) * 1000)}
        raise ValueError('invalid speech request')
    except SpeechInputError:
        return {'type': 'speech', 'error': 'speech_stt_audio'}
    except Exception as error:
        # Do not log utterances, transcripts or exception text that may contain them.
        code = ('speech_files' if isinstance(error, SpeechAssetsError) else 'speech_tools' if isinstance(error, ImportError) else
                {'warm': 'speech_warm', 'stt': 'speech_stt', 'tts': 'speech_tts'}.get(operation, 'speech_unavailable'))
        return {'type': 'warmed' if operation == 'warm' else 'speech', 'error': code}


def serve(model, workers=1):
    """Requests are answered in order, except numbered `tts` ones, which share one model across `workers` threads."""
    show({'type': 'ready'})
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='newai-tts') if workers > 1 else None
    running = set()

    def answer(request, ident):
        payload = reply(model, request)
        show(payload if ident is None else {**payload, 'id': ident})

    for line in sys.stdin:
        try:
            request = json.loads(line)
        except ValueError:
            request = None
        fields = request if isinstance(request, dict) else {}
        ident = fields.get('id') if type(fields.get('id')) is int else None
        if pool is not None and ident is not None and fields.get('operation') == 'tts':
            running = {job for job in running if not job.done()}
            running.add(pool.submit(answer, request, ident))
            continue
        wait(running)
        running.clear()
        answer(request, ident)
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)


if __name__ == '__main__':
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--root', type=Path, default=ROOT)
    cli.add_argument('--tts-only', action='store_true')
    cli.add_argument('--threads', type=int, choices=(1, 2), default=2)
    cli.add_argument('--workers', type=int, choices=(1, 2), default=1)
    cli.add_argument('--listen-on-demand', action='store_true')
    args = cli.parse_args()
    try:
        model = Speech(args.root, tts_only=args.tts_only, threads=args.threads, on_demand=args.listen_on_demand)
    except (FileNotFoundError, SpeechAssetsError):
        show({'type': 'ready', 'error': 'speech_files'})
        sys.exit(1)
    except ImportError:
        show({'type': 'ready', 'error': 'speech_tools'})
        sys.exit(1)
    except Exception:
        show({'type': 'ready', 'error': 'speech_load'})
        sys.exit(1)
    serve(model, args.workers)
