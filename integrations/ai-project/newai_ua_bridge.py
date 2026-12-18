"""Drop-in Ai-project get_response() provider; all inference stays in a local child process."""

import base64
from collections import deque
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import shutil
import subprocess
import sys
from threading import Lock, Thread
from time import monotonic

from ua_diagnostics import diagnostic
from ua_speech import Player, play_approved


MAX_WIRE = 12 * 1024 * 1024
WORKER_ENV = {'PATH', 'SYSTEMROOT', 'WINDIR', 'HOME', 'USERPROFILE', 'TMP', 'TEMP',
              'NEWAI_MODEL_ROOT', 'NEWAI_GGUF', 'NEWAI_THREADS', 'NEWAI_GPU', 'NEWAI_UA_PRESET', 'NEWAI_NATIVE',
              'LD_LIBRARY_PATH', 'DYLD_LIBRARY_PATH'}


def worker_environment():
    # Do not pass bot, broadcast or hosting credentials to model children.
    return {key: value for key, value in os.environ.items() if key.upper() in WORKER_ENV}


class Worker:
    def __init__(self, command, cwd, env=None):
        self.inbox = Queue(maxsize=2)
        self.slots = {}
        self.last_id = 0
        self.ended = False
        self.slot_lock = Lock()
        self.write_lock = Lock()
        self.proc = subprocess.Popen(command, cwd=cwd, env=env if env is not None else worker_environment(), stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      encoding='utf-8', text=True, bufsize=1)
        Thread(target=self._reader, daemon=True).start()
        try:
            self._next('ready', 120)
        except BaseException:
            self.close()
            raise

    def _reader(self):
        try:
            while line := self.proc.stdout.readline(MAX_WIRE + 1):
                if len(line) > MAX_WIRE or not line.endswith('\n'):
                    break
                message = json.loads(line)
                slot = self.slots.get(message.get('id')) if isinstance(message, dict) else None
                (self.inbox if slot is None else slot).put_nowait(message)
        except (Full, ValueError, OSError):
            pass
        finally:
            with self.slot_lock:
                self.ended = True
                waiting = list(self.slots.values())
            for queue in (self.inbox, *waiting):
                try:
                    queue.put_nowait(None)
                except Full:
                    pass

    def _next(self, kind, timeout):
        try:
            result = self.inbox.get(timeout=timeout)
        except Empty as error:
            raise RuntimeError('로컬 NewAI가 제시간에 응답하지 않았어요.') from error
        return self._checked(result, kind)

    @staticmethod
    def _checked(result, kind):
        if not isinstance(result, dict) or result.get('type') != kind or result.get('error'):
            raise RuntimeError('로컬 NewAI의 모델 또는 음성 응답을 읽을 수 없어요.')
        return result

    def exchange_data(self, request, kind, timeout):
        with self.write_lock:
            self.proc.stdin.write(json.dumps(request, ensure_ascii=False) + '\n')
            self.proc.stdin.flush()
        return self._next(kind, timeout)

    def exchange_overlapping(self, request, kind, timeout):
        """Like exchange_data, but several threads may wait at once; each reply carries the number it was sent with."""
        with self.slot_lock:
            if self.ended:
                raise RuntimeError('로컬 NewAI가 종료됐어요.')
            self.last_id += 1
            ident = self.last_id
            slot = self.slots[ident] = Queue(maxsize=1)
        try:
            with self.write_lock:
                self.proc.stdin.write(json.dumps({**request, 'id': ident}, ensure_ascii=False) + '\n')
                self.proc.stdin.flush()
            try:
                result = slot.get(timeout=timeout)
            except Empty as error:
                raise RuntimeError('로컬 NewAI가 제시간에 응답하지 않았어요.') from error
            return self._checked(result, kind)
        finally:
            with self.slot_lock:
                self.slots.pop(ident, None)

    def exchange(self, request, kind, timeout):
        result = self.exchange_data(request, kind, timeout)
        if kind == 'answer':
            diagnostic('answer', first_ms=result.get('first_ms'), ms=result.get('generation_ms'))
        reply = result.get('text')
        if not isinstance(reply, str):
            raise RuntimeError('로컬 NewAI가 잘못된 답변 형식을 반환했어요.')
        return reply

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=3)
        try:
            self.proc.stdin.close()
        finally:
            self.proc.stdout.close()


class NewAIUABridge:
    def __init__(self, *, rehearsal=False, voice=False, worker_command=None, root=None, preset=None):
        root = root or os.getenv('NEWAI_ROOT')
        if not root:
            raise ValueError('NEWAI_ROOT에 NewAI 폴더의 절대 경로를 설정해 주세요.')
        self.root = Path(root).expanduser().resolve()
        venv = self.root / ('.venv/Scripts/python.exe' if os.name == 'nt' else '.venv/bin/python')
        self.python = os.getenv('NEWAI_PYTHON') or (str(venv) if venv.is_file() else sys.executable)
        self.preset = preset
        self.node = os.getenv('NEWAI_NODE', 'node')
        self.worker_command = tuple(worker_command) if worker_command is not None else None
        self.worker = self.speech = None
        self.rehearsal = rehearsal
        self.voice = voice
        self.history = deque(maxlen=3)
        self.last_turn = 0
        self.lock = Lock()
        self.shared = None
        if ticket := os.getenv('NEWAI_SERVICE_TICKET'):
            from workbench_client import Workbench
            self.shared = Workbench(ticket, 'broadcast')

    def _start_model(self):
        if self.worker is None:
            script = self.root / 'model/gguf-context.mjs'
            if self.worker_command is None and not script.is_file():
                raise FileNotFoundError('NEWAI_ROOT가 NewAI 폴더를 가리키는지 확인해 주세요.')
            command = self.worker_command if self.worker_command is not None else [self.node, str(script), 'serve-ua']
            env = worker_environment()
            if self.preset:
                env['NEWAI_UA_PRESET'] = self.preset
            self.worker = Worker(command, self.root, env)

    def prepare_model(self):
        with self.lock:
            if self.shared:
                return self.shared.request('ready')
            else:
                self._start_model()

    def _answer(self, message, *, broadcast='', source=None, cancel=None, history=None, progress=None):
        if self.shared:
            return self.shared.request('answer', prompt=message, voice=self.voice, broadcast=broadcast,
                                       source=source, cancel=cancel, history=history, progress=progress).strip()[:350]
        self._start_model()
        if broadcast:
            return self.worker.exchange({'prompt': message, 'history': [], 'voice': self.voice,
                                         'broadcast': broadcast}, 'answer', 55 if self.voice else 130).strip()[:350]
        if monotonic() - self.last_turn >= 900:
            self.history.clear()
        text = self.worker.exchange({'prompt': message, 'history': list(self.history) if self.rehearsal else [],
                                     'voice': self.voice}, 'answer', 55 if self.voice else 130).strip()
        if self.rehearsal and text:
            self.history.append({'user': message, 'assistant': text[:500]})
            self.last_turn = monotonic()
        return text[:350]

    def _response(self, message, *, broadcast='', source=None, cancel=None, history=None, progress=None):
        if not isinstance(message, str) or not (text := message.strip()[:420]):
            return
        with self.lock:
            try:
                result = self._answer(text, broadcast=broadcast, source=source, cancel=cancel, history=history, progress=progress)
            except (OSError, RuntimeError):
                if self.worker:
                    self.worker.close()
                    self.worker = None
                raise
        if result:
            yield result

    def get_response(self, message):
        """Ai-project Studio/CLI contract: an iterable of strings; never tool commands."""
        return self._response(message)

    def broadcast_candidate(self, message, *, retry=False, source=None, cancel=None, history=None, progress=None):
        return self._response(message, broadcast='retry' if retry else 'first', source=source, cancel=cancel,
                              history=history, progress=progress)

    def transcribe(self, pcm, cancel):
        if not self.shared:
            raise RuntimeError('마이크 리허설에는 공통 처리 연결이 필요해요.')
        return self.shared.request('stt', pcm=base64.b64encode(pcm).decode('ascii'), cancel=cancel)

    def prepare_listening(self):
        """A microphone was chosen: load recognition now so the first recording does not wait for it."""
        if self.shared:
            self.shared.request('warm', listen=True)

    def prepare_voice(self):
        if not self.voice:
            return
        with self.lock:
            self._start_voice()

    def _start_voice(self):
        if self.speech is not None:
            return
        if not shutil.which('ffplay'):
            raise RuntimeError('음성을 재생하려면 ffplay를 설치하고 실행 경로에 추가해 주세요.')
        if self.shared:
            self.shared.request('warm')
            return
        started = monotonic()
        # One synthesis model; the next sentence is synthesized by a second thread of the same process.
        worker = Worker([self.python, '-u', str(self.root / 'model/speech_runtime.py'), '--tts-only', '--threads', '1',
                         '--workers', '2'], self.root)
        try:
            worker.exchange_data({'operation': 'warm'}, 'warmed', 75)
        except BaseException:
            worker.close()
            raise
        self.speech = worker
        diagnostic('tts_warm', ms=round((monotonic() - started) * 1000))

    def _close_voice(self):
        if worker := self.speech:
            self.speech = None
            worker.close()

    def read_aloud(self, answer, *, motion=None, caption=None, approved_at=None, cancel=None):
        if not self.voice:
            return
        player = shutil.which('ffplay')
        if not player:
            raise RuntimeError('음성을 재생하려면 ffplay를 설치하고 실행 경로에 추가해 주세요.')
        with self.lock:
            try:
                if self.shared:
                    def synth(text):
                        return base64.b64decode(self.shared.request('tts', text=text, cancel=cancel), validate=True)
                    return play_approved(answer, synth, Player(player, cancel=cancel), parallel=synth,
                                         motion=motion, caption=caption, approved_at=approved_at, cancel=cancel)
                self._start_voice()

                worker = self.speech

                def synth(text):
                    result = worker.exchange_overlapping({'operation': 'tts', 'text': text}, 'speech', 75)
                    if not isinstance(result.get('text'), str):
                        raise RuntimeError('로컬 NewAI가 잘못된 음성 형식을 반환했어요.')
                    return base64.b64decode(result['text'], validate=True)

                return play_approved(answer, synth, Player(player), parallel=synth,
                                     motion=motion, caption=caption, approved_at=approved_at)
            except BaseException:
                self._close_voice()
                raise

    def reset(self):
        with self.lock:
            self.history.clear()

    def close(self):
        with self.lock:
            self.history.clear()
            try:
                if self.worker is not None:
                    self.worker.close()
                    self.worker = None
            finally:
                self._close_voice()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
