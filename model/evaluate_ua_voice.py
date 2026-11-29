"""Compare synthetic sample PCM latency on one computer; no microphone or live audio required."""
import base64
import json
import os
from pathlib import Path
import re
import shutil
from statistics import median
import sys
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'integrations/ai-project'))
from newai_ua_bridge import Worker
from ua_speech import Player, play_approved, speech_chunks


SAMPLES = (
    '안녕하세요, 유아예요. 오늘은 돌집 입구에 랜턴을 달아 볼게요.',
    '방송이 많이 떨렸겠어요. 처음부터 완벽하지 않아도 괜찮아요. 오늘 여기까지 온 것만으로도 충분해요.',
    '유아라면 길의 모서리에 횃불을 세울래요. 돌벽과 대비되는 나무 기둥을 입구 양쪽에 놓으면 먼 곳에서도 찾기 쉬워요.',
)


class MeasuredPlayer(Player):
    def __init__(self, ffplay, started):
        super().__init__(ffplay)
        self.started = started
        self.clock_ms = None

    def options(self):
        return ['-stats']

    def read_status(self):
        import io
        with io.TextIOWrapper(self.proc.stderr, encoding='utf-8', errors='replace', newline='') as stream:
            for line in stream:
                clock = re.match(r'^\s*([0-9]+\.[0-9]+) M-A:', line)
                if clock and float(clock[1]) > 0 and self.clock_ms is None:
                    self.clock_ms = round((monotonic() - self.started) * 1000)


def run():
    ffplay = shutil.which('ffplay')
    if not ffplay:
        raise RuntimeError('ffplay is required')
    os.environ['SDL_AUDIODRIVER'] = 'dummy'
    rows = []
    for mode in ('legacy-full', 'warm-full', 'warm-split'):
        tts_only = mode != 'legacy-full'
        start = monotonic()
        worker = Worker([sys.executable, '-u', str(ROOT / 'model/speech_runtime.py'),
                         *(['--tts-only'] if tts_only else [])], ROOT)
        try:
            if tts_only:
                worker.exchange_data({'operation': 'warm'}, 'warmed', 75)
            startup_ms = round((monotonic() - start) * 1000)

            def synth(text):
                return base64.b64decode(worker.exchange({'operation': 'tts', 'text': text}, 'speech', 75))

            samples = []
            for text in SAMPLES:
                start = monotonic()
                player = MeasuredPlayer(ffplay, start)
                if mode == 'warm-split':
                    metrics = play_approved(text, synth, player, approved_at=start)
                else:
                    pcm = synth(text)
                    if not pcm:
                        raise RuntimeError('TTS produced no audio')
                    try:
                        player.start()
                        first_ms = round((monotonic() - start) * 1000)
                        player.write(pcm)
                        player.finish()
                    finally:
                        player.stop()
                    metrics = {'first_ms': first_ms, 'total_ms': round((monotonic() - start) * 1000)}
                if player.clock_ms is None:
                    raise RuntimeError('No dummy playback clock was observed')
                samples.append({'sample': text, 'chars': len(text), 'pieces': len(speech_chunks(text)) if mode == 'warm-split' else 1,
                                'dummy_audio_clock_ms': player.clock_ms, **metrics})
            clocks = [r['dummy_audio_clock_ms'] for r in samples if r['dummy_audio_clock_ms'] is not None]
            rows.append({'mode': mode, 'startup_ms': startup_ms,
                         'median_handoff_ms': median(r['first_ms'] for r in samples),
                         'median_total_ms': median(r['total_ms'] for r in samples),
                         'median_dummy_audio_clock_ms': median(clocks) if clocks else None, 'samples': samples})
        finally:
            worker.close()
    return {'audio': 'ffplay with SDL dummy output', 'handoff': 'first PCM handed to playback process, not heard audio',
            'total': 'player exit after final PCM', 'runs': rows}


if __name__ == '__main__':
    print(json.dumps(run(), indent=2, ensure_ascii=False))
