"""Synthesize and play only an approved reply. Buffers never touch disk."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from contextlib import nullcontext
import io
import re
import os
import subprocess
from threading import Condition, Lock, Thread
from time import monotonic
import unicodedata

from ua_diagnostics import diagnostic
from ua_vts import pcm_levels


BYTES_PER_SECOND = 192_000
LEVEL_STEP = .025
CLOCK = re.compile(r'^\s*(-?\d+(?:\.\d+)?|nan)\s+(?:M-A|A-V)?:')


def speech_chunks(answer):
    normalized = unicodedata.normalize('NFC', answer)
    clean = ' '.join(re.sub(r'https?://\S+|<[@#][^>]+>|[`*_#~]', '', normalized, flags=re.IGNORECASE).split())[:180].strip()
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
        self.observe = None

    def options(self):
        return []

    def read_status(self):
        with io.TextIOWrapper(self.proc.stderr, encoding='utf-8', errors='replace', newline=None) as stream:
            for line in stream:
                self.status_line(line)

    def status_line(self, line):
        if clock := CLOCK.match(line):
            if self.observe is not None and clock[1] != 'nan':
                self.observe(float(clock[1]))
        elif line.strip():
            self.audio_error = True

    def environment(self):
        allowed = {'PATH', 'SYSTEMROOT', 'WINDIR', 'HOME', 'USERPROFILE', 'TMP', 'TEMP', 'SDL_AUDIODRIVER',
                   'XDG_RUNTIME_DIR', 'PULSE_SERVER', 'DISPLAY', 'LD_LIBRARY_PATH', 'DYLD_LIBRARY_PATH'}
        return {key: value for key, value in os.environ.items() if key.upper() in allowed}

    def start(self):
        self.proc = subprocess.Popen([self.ffplay, '-nodisp', '-autoexit', '-loglevel', 'error', '-stats', *self.options(),
                                      '-probesize', '32', '-analyzeduration', '0', '-f', 's16le',
                                      '-ar', '48000', '-ac', '2', '-i', 'pipe:0'], stdin=subprocess.PIPE,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                      env=self.environment())
        self.reader = Thread(target=self.read_status, daemon=True)
        self.reader.start()

    def write(self, pcm):
        self.proc.stdin.write(pcm)
        self.proc.stdin.flush()

    def finish(self):
        self.proc.stdin.close()
        code = self.proc.wait(timeout=45)
        self.reader.join(timeout=1)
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
            self.reader.join(timeout=1)


def glyphs(text):
    groups = []
    for char in unicodedata.normalize('NFC', text):
        if groups and (unicodedata.category(char).startswith('M') or '\U0001f3fb' <= char <= '\U0001f3ff'):
            groups[-1] += char
        else:
            groups.append(char)
    return groups


class Captions:
    """Only one OBS writer. It never holds up the audio clock or the VTube Studio track."""
    def __init__(self, write):
        self.write = write
        self.target = []
        self.condition = Condition()
        self.done = False
        self.cancelled = False
        self.failed = False
        self.thread = Thread(target=self.run, daemon=True, name='newai-captions')
        self.thread.start()

    def offer(self, target):
        with self.condition:
            if not self.cancelled and len(target) > len(self.target):
                self.target = target
                self.condition.notify()

    def run(self):
        shown = 0
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.cancelled or self.done or len(self.target) > shown)
                if self.cancelled or (self.done and len(self.target) <= shown):
                    return
                # If OBS is slow, catch up rather than replaying seconds of old character events.
                shown = len(self.target) if self.done or len(self.target) - shown > 5 else shown + 1
                display = ''.join(self.target[:shown])
                if not display.strip() or display.endswith(' '):
                    continue
            try:
                self.write(display)
            except Exception:
                self.failed = True
                diagnostic('caption_failed')
                return

    def close(self, *, finish):
        with self.condition:
            self.done = True
            self.cancelled = not finish
            self.condition.notify_all()
        self.thread.join(timeout=1.)
        if self.thread.is_alive():
            with self.condition:
                self.cancelled = True
                self.condition.notify_all()
            self.failed = True


class PlaybackTimeline:
    def __init__(self, caption, motion):
        self.captions = Captions(caption) if caption is not None else None
        self.motion = motion
        self.lock = Lock()
        self.segments = []
        self.text = []
        self.length = 0.
        self.saw_clock = False
        self.last_clock = None
        self.wait_for_resume = False

    def add(self, text, pcm):
        duration = len(pcm) / BYTES_PER_SECOND
        levels = list(pcm_levels(pcm, LEVEL_STEP)) if self.captions or self.motion else []
        spoken = [i for i, level in enumerate(levels) if level > .03]
        left, right = (spoken[0] * LEVEL_STEP, min(duration, (spoken[-1] + 1) * LEVEL_STEP)) if spoken else (0, duration)
        with self.lock:
            offset = len(self.text)
            letters = glyphs((' ' if offset else '') + text)
            # ffplay extrapolates its clock when the input runs dry. Do not use that
            # old clock for a late chunk until the next decoded audio resets it.
            if offset and self.last_clock is not None and self.last_clock > self.length + .10:
                self.wait_for_resume = True
            self.segments.append((self.length, duration, levels, left, right, offset, len(letters)))
            self.text.extend(letters)
            self.length += duration

    def observe(self, seconds):
        if seconds < 0:
            return
        self.saw_clock = True
        level, count = None, 0
        with self.lock:
            if self.wait_for_resume and (seconds < self.segments[-1][0] + .04 or
                                         self.last_clock is not None and seconds < self.last_clock - .08):
                self.wait_for_resume = False
            self.last_clock = seconds
            for index, (start, duration, levels, left, right, offset, size) in enumerate(self.segments):
                if index and self.wait_for_resume:
                    break
                position = seconds - start
                if position < 0:
                    break
                if position < duration and levels:
                    level = levels[min(len(levels) - 1, int(position / LEVEL_STEP))]
                if position >= right:
                    count = offset + size
                elif position >= left:
                    count = offset + min(size, 1 + int((position - left) * size / max(.001, right - left)))
            if self.captions:
                self.captions.offer(self.text[:count])
        if self.motion:
            self.motion.follow(level)

    def close(self, *, finish):
        if self.motion:
            self.motion.follow(None)
        if not self.captions:
            return
        if finish:
            # Normal exit only. On ffplay builds without a usable clock, never show text early.
            if not self.saw_clock:
                diagnostic('playback_clock_missing')
            self.captions.offer(self.text.copy())
        self.captions.close(finish=finish)
        if finish and self.captions.failed:
            raise RuntimeError('OBS 자막 연결이 끊겼어요. 음성 재생은 마쳤어요.')


def _next_with_reserve(future, elapsed, first, second, pcm):
    # If the second segment is much longer, hold a small reserve rather than immediately starving the player.
    expected_remaining = elapsed * max(0., len(second) / max(1, len(first)) - 1)
    reserve = min(1.25, max(0., expected_remaining - len(pcm) / BYTES_PER_SECOND + .18))
    if reserve:
        try:
            future.result(timeout=reserve)
        except FutureTimeout:
            pass


def play_approved(answer, synth, player, *, parallel=None, motion=None, caption=None, approved_at=None):
    started = approved_at if approved_at is not None else monotonic()
    chunks = speech_chunks(answer)
    if not chunks:
        raise RuntimeError('읽을 수 있는 답변이 없어요.')
    first_ms = None
    pool = None
    handoffs = []
    try:
        with motion if motion is not None else nullcontext() as track:
            timeline = PlaybackTimeline(caption, track)
            player.observe = timeline.observe
            completed = False
            try:
                future = None
                if parallel is not None and len(chunks) == 2:
                    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='newai-tts-next')
                    future = pool.submit(parallel, chunks[1])
                synthesis_started = monotonic()
                for index, chunk in enumerate(chunks):
                    pcm = future.result() if index == 1 and future is not None else synth(chunk)
                    if not pcm or len(pcm) % 4:
                        raise RuntimeError('말할 수 있는 음성을 만들지 못했어요.')
                    if index == 0:
                        if future is not None:
                            _next_with_reserve(future, monotonic() - synthesis_started, chunk, chunks[1], pcm)
                        player.start()
                        first_ms = round((monotonic() - started) * 1000)
                        diagnostic('voice_ready', ms=first_ms, chars=len(chunk))
                    timeline.add(chunk, pcm)
                    handoffs.append({'ms': round((monotonic() - started) * 1000), 'samples': len(pcm) // 4})
                    player.write(pcm)
                if first_ms is not None:
                    player.finish()
                    completed = True
            finally:
                try:
                    player.stop()
                finally:
                    timeline.close(finish=completed)
    except (KeyboardInterrupt, InterruptedError):
        diagnostic('voice_cancel')
        raise
    finally:
        if pool:
            pool.shutdown(wait=False, cancel_futures=True)
    total_ms = round((monotonic() - started) * 1000)
    diagnostic('voice_done', ms=total_ms, chunks=len(chunks))
    return {'first_ms': first_ms, 'total_ms': total_ms, 'handoffs': handoffs}
