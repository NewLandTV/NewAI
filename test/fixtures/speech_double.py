"""The real speech request loop with a scripted model, so protocol tests need no weights."""

from pathlib import Path
import sys
from threading import Barrier, Event

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'model'))
import speech_runtime


class Double:
    warmed = False
    warm = speech_runtime.Speech.warm

    def __init__(self):
        self.loads = 0
        self.fast_done = Event()
        self.pair = Barrier(2, timeout=10)

    def listen(self):
        self.loads += 1

    def transcript(self, pcm):
        return f'loads={self.loads}'

    def synth(self, text):
        if text == 'slow':
            # Finishes only after a later request has: an in-order, one-at-a-time loop would wait forever.
            if not self.fast_done.wait(10):
                raise RuntimeError('requests did not overlap')
        elif text == 'fast':
            self.fast_done.set()
        elif text.startswith('pair'):
            self.pair.wait()
        return text.encode()


workers = int(sys.argv[sys.argv.index('--workers') + 1]) if '--workers' in sys.argv else 1
speech_runtime.serve(Double(), workers)
