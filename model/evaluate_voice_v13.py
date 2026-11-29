"""Paired, offline benchmark using only synthetic Korean PCM. No microphone or broadcast."""
import argparse
import base64
from contextlib import ExitStack
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
from statistics import median
import subprocess
import sys
from time import monotonic
import unicodedata

from fetch_runtime import ROOT as MODELS, checksum
from speech_runtime import Speech

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'integrations/ai-project'))
from newai_ua_bridge import Worker
from ua_speech import BYTES_PER_SECOND, LEVEL_STEP, Player, play_approved, speech_chunks
from ua_vts import pcm_levels


SAMPLES = (
    '안녕하세요, 유아예요. 오늘은 돌집 입구에 랜턴을 달아 볼게요.',
    '방송이 많이 떨렸겠어요. 처음부터 완벽하지 않아도 괜찮아요. 오늘 여기까지 온 것만으로도 충분해요.',
    '유아라면 길의 모서리에 횃불을 세울래요. 돌벽과 대비되는 나무 기둥을 입구 양쪽에 놓으면 먼 곳에서도 찾기 쉬워요.',
    '네, 같이 해봐요. 넓은 광장 끝으로 가서 돌계단이나 나무 표지판부터 찾으면 길을 잃어도 다시 돌아오기 쉬워요.',
)
ASR_SAMPLES = (
    '제가 말한 화분 이름이 뭐였죠?', '철광석 여덟 개와 참나무 세 개를 가져올게요.',
    '다음 방송은 토요일 저녁 일곱 시에 시작해요.', '도서관 옆 빨간 우체통에서 기다려 주세요.',
    '지수와 현우가 마을 입구에 표지판을 세웠어요.', '왼쪽은 조용하지만 오른쪽에는 바람 소리가 나요.',
)
TINY = 'dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1'


class TrackingPlayer(Player):
    def __init__(self, ffplay, zero):
        super().__init__(ffplay)
        self.zero = zero
        self.samples = []

    def environment(self):
        return {**super().environment(), 'SDL_AUDIODRIVER': 'dummy'}

    def start(self):
        observe = self.observe

        def record(media):
            self.samples.append((monotonic() - self.zero, media))
            observe(media)

        self.observe = record
        super().start()


def active_bounds(pcm):
    active = [index for index, level in enumerate(pcm_levels(pcm, LEVEL_STEP)) if level > .03]
    if not active:
        raise RuntimeError('No audible PCM blocks in synthetic sample')
    return active[0] * LEVEL_STEP, min(len(pcm) / BYTES_PER_SECOND, (active[-1] + 1) * LEVEL_STEP)


def playback_timing(pcm, samples, handoffs):
    chunks = [len(audio) / BYTES_PER_SECOND for audio in pcm]
    a, b = (active_bounds(audio) for audio in pcm)
    first = next(wall for wall, media in samples if media >= a[0])
    boundary = chunks[0]
    resume = max((index for index in range(1, len(samples)) if samples[index - 1][1] - samples[index][1] > .08), default=0)
    first_origins = [wall - media for wall, media in samples[:resume or None] if a[0] + .10 <= media <= a[1] - .10]
    second_origins = [wall - media for wall, media in samples[resume:] if
                      wall >= handoffs[1]['ms'] / 1000 + .08 and
                      boundary + b[0] + .10 <= media <= boundary + b[1] - .10]
    drift = max(0., median(second_origins) - median(first_origins))
    intrinsic = boundary - a[1] + b[0]
    return {'first_voice_ms': round(first * 1000), 'gap_ms': round((intrinsic + drift) * 1000),
            'clock_gap_ms': round(drift * 1000), 'intrinsic_gap_ms': round(intrinsic * 1000),
            'pcm_ms': round(sum(chunks) * 1000)}


def playback_runs(ffplay, repeats, selected):
    startup, rows = {}, []
    with ExitStack() as stack:
        def start_worker(threads):
            worker = Worker([sys.executable, '-u', str(ROOT / 'model/speech_runtime.py'),
                             '--tts-only', '--threads', str(threads)], ROOT)
            stack.callback(worker.close)
            worker.exchange_data({'operation': 'warm'}, 'warmed', 75)
            return worker

        started = monotonic()
        legacy = start_worker(2)
        startup['sequential'] = round((monotonic() - started) * 1000)
        started = monotonic()
        first, second = start_worker(1), start_worker(1)
        startup['parallel'] = round((monotonic() - started) * 1000)

        for repeat in range(repeats):
            for index in selected:
                text = SAMPLES[index - 1]
                parts = speech_chunks(text)
                assert len(parts) == 2
                modes = ('sequential', 'parallel') if (repeat + index) % 2 == 0 else ('parallel', 'sequential')
                for mode in modes:
                    captured = {}

                    def using(worker):
                        def synth(part):
                            audio = base64.b64decode(worker.exchange({'operation': 'tts', 'text': part}, 'speech', 75), validate=True)
                            captured[part] = audio
                            return audio
                        return synth

                    started = monotonic()
                    player = TrackingPlayer(ffplay, started)
                    stats = play_approved(text, using(legacy if mode == 'sequential' else first), player,
                                          parallel=using(second) if mode == 'parallel' else None,
                                          caption=lambda _: None, approved_at=started)
                    rows.append({'mode': mode, 'sample': index, 'repeat': repeat + 1, **stats,
                                 **playback_timing([captured[part] for part in parts], player.samples, stats['handoffs'])})
    return {'startup_ms': startup, 'samples': [{'id': index, 'text': SAMPLES[index - 1],
                                                'parts': speech_chunks(SAMPLES[index - 1])} for index in selected], 'runs': rows}


def edit_distance(a, b):
    row = list(range(len(b) + 1))
    for index, left in enumerate(a, 1):
        last, row[0] = row[0], index
        for j, right in enumerate(b, 1):
            old = row[j]
            row[j] = min(row[j] + 1, row[j - 1] + 1, last + (left != right))
            last = old
    return row[-1]


def letters(text):
    return ''.join(ch for ch in unicodedata.normalize('NFC', text).casefold() if ch.isalnum())


def recognize(tiny, repeats):
    if checksum(tiny / 'model.bin') != TINY:
        raise ValueError('Unexpected faster-whisper-tiny weights')
    import numpy as np

    tts = Speech(MODELS, tts_only=True)
    rng = np.random.default_rng(322)
    inputs = []
    for text in ASR_SAMPLES:
        clean = tts.synth(text)
        mono = np.frombuffer(clean, dtype='<i2')[::2].astype(np.float64)
        noise = rng.standard_normal(len(mono))
        noise *= np.sqrt(np.mean(mono ** 2) / np.mean(noise ** 2)) * 10 ** (-10 / 20)
        noisy = np.repeat(np.clip(mono + noise, -32768, 32767).astype('<i2'), 2).tobytes()
        inputs.extend(((text, 'clean', clean), (text, 'white_noise_10dB', noisy)))
    del tts

    results = {}
    for label, path in (('base', MODELS / 'whisper'), ('tiny', tiny)):
        speech = Speech(MODELS, asr_path=path)
        speech.transcript(inputs[0][2])
        samples = []
        for reference, condition, pcm in inputs:
            seconds = len(pcm) / BYTES_PER_SECOND
            assert .28 < seconds <= 12
            timings, transcripts = [], []
            for _ in range(repeats):
                start = monotonic()
                transcripts.append(speech.transcript(pcm))
                timings.append(round((monotonic() - start) * 1000))
            ref = letters(reference)
            samples.append({'condition': condition, 'reference': reference, 'transcripts': transcripts,
                            'reference_chars': len(ref), 'edits': [edit_distance(ref, letters(t)) for t in transcripts],
                            'pcm_ms': round(seconds * 1000), 'ms': timings})
        results[label] = samples
        del speech
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--asr-tiny', type=Path)
    parser.add_argument('--repeats', type=int, default=3, choices=range(1, 6))
    parser.add_argument('--section', choices=('all', 'asr', 'playback'), default='all')
    parser.add_argument('--samples', nargs='+', type=int, choices=range(1, len(SAMPLES) + 1), default=list(range(1, len(SAMPLES) + 1)))
    args = parser.parse_args()
    if args.section != 'playback' and args.asr_tiny is None:
        parser.error('--asr-tiny requires the pinned Systran faster-whisper-tiny model directory')
    ffplay = shutil.which('ffplay')
    if not ffplay:
        parser.error('ffplay is required')
    cpu = platform.processor() or platform.machine()
    if Path('/proc/cpuinfo').exists():
        match = re.search(r'^model name\s*:\s*(.+)$', Path('/proc/cpuinfo').read_text(), re.M)
        if match:
            cpu = match[1]
    result = {'cpu': cpu, 'cpus': os.cpu_count(), 'system': platform.system(), 'python': platform.python_version(),
              'ffplay': subprocess.check_output([ffplay, '-version'], text=True).splitlines()[0],
              'libraries': {name: importlib.metadata.version(name) for name in ('onnxruntime', 'faster-whisper', 'ctranslate2', 'numpy')},
              'repeats': args.repeats, 'virtual_output': 'ffplay SDL dummy, not an audio device or OBS output'}
    if args.section in ('all', 'playback'):
        result['playback'] = playback_runs(ffplay, args.repeats, list(dict.fromkeys(args.samples)))
    if args.section in ('all', 'asr'):
        result['asr'] = recognize(args.asr_tiny, args.repeats)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
