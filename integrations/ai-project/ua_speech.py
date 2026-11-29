"""Synthesize and play only an approved reply. Buffers never touch disk."""
from contextlib import nullcontext
import re
import os
import subprocess
from threading import Thread
from time import monotonic

from ua_diagnostics import diagnostic


def speech_chunks(answer):
    clean = ' '.join(re.sub(r'https?://\S+|<[@#][^>]+>|[`*_#~]', '', answer).split())[:180].strip()
    match = next((m for m in re.finditer(r'[.!?。！？](?=\s|$)', clean) if m.end() >= 9), None)
    if match and match.end() <= 90 and clean[match.end():].strip():
        return [clean[:match.end()], clean[match.end():].strip()]
    if len(clean) > 70:
        cut = clean.rfind(' ', 28, 66)
        if cut != -1:
            return [clean[:cut], clean[cut + 1:]]
    return [clean] if clean else []


class Player:
    def __init__(self, ffplay):
        self.ffplay = ffplay
        self.proc = None
        self.reader = None
        self.audio_error = False

    def options(self):
        return []

    def read_status(self):
        with self.proc.stderr as stream:
            while stream.read(1024):
                self.audio_error = True

    def start(self):
        allowed = {'PATH', 'SYSTEMROOT', 'WINDIR', 'HOME', 'USERPROFILE', 'TMP', 'TEMP', 'SDL_AUDIODRIVER',
                   'XDG_RUNTIME_DIR', 'PULSE_SERVER', 'DISPLAY', 'LD_LIBRARY_PATH', 'DYLD_LIBRARY_PATH'}
        self.proc = subprocess.Popen([self.ffplay, '-nodisp', '-autoexit', '-loglevel', 'error', *self.options(),
                                      '-probesize', '32', '-analyzeduration', '0', '-f', 's16le',
                                      '-ar', '48000', '-ac', '2', '-i', 'pipe:0'], stdin=subprocess.PIPE,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                     env={k: v for k, v in os.environ.items() if k.upper() in allowed})
        self.reader = Thread(target=self.read_status, daemon=True)
        self.reader.start()

    def write(self, pcm):
        self.proc.stdin.write(pcm)
        self.proc.stdin.flush()

    def finish(self):
        self.proc.stdin.close()
        code = self.proc.wait(timeout=45)
        self.reader.join(timeout=2)
        if code or self.audio_error:
            raise RuntimeError('로컬 오디오 재생 장치를 열 수 없어요.')

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)
        if self.proc is not None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
        if self.reader is not None:
            self.reader.join(timeout=2)


def play_approved(answer, synth, player, *, motion=None, approved_at=None):
    started = approved_at if approved_at is not None else monotonic()
    chunks = speech_chunks(answer)
    first_ms = None
    try:
        with motion if motion is not None else nullcontext() as track:
            for chunk in chunks:
                pcm = synth(chunk)
                if not pcm:
                    continue
                if first_ms is None:
                    player.start()
                    first_ms = round((monotonic() - started) * 1000)
                    diagnostic('voice_ready', ms=first_ms, chars=len(chunk))
                if track is not None:
                    track.queue(pcm)
                player.write(pcm)
            if first_ms is not None:
                player.finish()
    except (KeyboardInterrupt, InterruptedError):
        diagnostic('voice_cancel')
        raise
    finally:
        player.stop()
    total_ms = round((monotonic() - started) * 1000)
    diagnostic('voice_done', ms=total_ms, chunks=len(chunks))
    return {'first_ms': first_ms, 'total_ms': total_ms}
