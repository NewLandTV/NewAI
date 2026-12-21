"""Private workbench process for GUI review, live chat, and one VTS motion owner."""
import argparse
from collections import deque
from contextlib import ExitStack
from hashlib import blake2s
import json
import os
import re
from secrets import token_bytes
import subprocess
import sys
from threading import Event, Lock, Thread
from time import monotonic, time

from newai_ua_bridge import NewAIUABridge
from ua_actions import ActionQueue
from ua_broadcast import viewer_question
from ua_director import Schedule, candidate, signature
from ua_obs import LocalOBS
from ua_vts import ActionReactor, Motion, STRENGTHS
from workbench_client import WorkbenchError


PREFIX = 'NEWAI_LIVE '
PLAY = {'explore': '탐험', 'flee': '위험 회피', 'observe': '동물 관찰', 'greet': '인사',
        'reply': '게임 대화', 'attention': '질문 듣기', 'collect': '물건 줍기'}
MODEL_STATES = {'queued': 'queued', 'loading': 'loading', 'processing': 'generating'}
ERROR_STATES = {'BUSY': 'busy', 'TIMEOUT': 'timed_out', 'EMPTY_ANSWER': 'empty', 'DISCONNECTED': 'disconnected',
                'AUTH': 'disconnected', 'PROVIDER_CONNECT': 'disconnected'}


class Session:
    def __init__(self, emit, *, live=False, motion_only=False, rehearsal=False):
        self.emit = emit
        self.state = Schedule(output_gap=8 if live else 0)
        self.actions = ActionQueue()
        self.closed = Event()
        self.motion_only = motion_only
        self.rehearsal = rehearsal
        self.play = ('', 0.)
        self.console = None
        self.retry_turn = None
        self.history = deque(maxlen=3)
        self.last_approved = 0.
        self.reactor = ActionReactor(self.actions, catalog=self.catalog)
        self.viewer_key = token_bytes(16)  # Session-only, opaque scheduling key, never an event field.

    def catalog(self, model, keys, head):
        self.emit('catalog', model=model, keys=keys, head=head)

    def stop(self):
        self.closed.set()
        self.state.stop()
        self.actions.configure(False, False)

    def status(self, code, *, retry=False):
        self.emit('status', code=code, retry=retry)

    def progress(self, phase):
        if not self.closed.is_set() and phase in MODEL_STATES:
            self.status(MODEL_STATES[phase])

    def command(self, data):
        if not isinstance(data, dict) or self.closed.is_set():
            return
        op = data.get('op')
        if op == 'stop':
            self.stop()
        elif op == 'play' and not self.rehearsal and isinstance(data.get('kind'), str):
            self.play = (PLAY.get(data['kind'], ''), monotonic())
        elif op == 'configure':
            auto = data.get('auto')
            self.actions.configure(data.get('detect'), data.get('execute'),
                                   auto if isinstance(auto, list) and not self.motion_only else (), data.get('bindings'))
        elif op == 'catalog':
            self.reactor.refresh.set()
        elif op in ('action', 'spoken_action') and isinstance(data.get('text'), str):
            self.actions.offer(data['text'], 'ua' if op == 'spoken_action' else 'local')
        elif op == 'decide_action' and type(data.get('id')) is int:
            self.actions.decide(data['id'], data.get('approve') is True)
        elif not self.motion_only and (op == 'talk' or (op == 'viewer' and self.rehearsal)) and isinstance(data.get('text'), str):
            text = data['text'].strip()[:420]
            source = 'viewer' if op == 'viewer' else 'host'
            if source == 'viewer' and text.startswith('!'):
                text = viewer_question(text)
            if not self.rehearsal and self.actions.offer(text, 'host'):
                self.status('approved_action')
            elif not signature(text):
                self.status('invalid_input')
            else:
                self.status('queued')
                self.retry_turn = None
                if not self.state.offer(source, text, synthetic=self.rehearsal):
                    self.status('viewer_duplicate')
        elif not self.motion_only and op == 'review' and isinstance(data.get('id'), str):
            self.state.choose('approve' if data.get('approve') is True else 'reject', data['id'])
        elif not self.motion_only and op == 'cancel':
            self.retry_turn = None
            self.state.cancel_current()
            self.status('cancelled')
        elif not self.motion_only and op == 'retry':
            if previous := self.retry_turn:
                self.retry_turn = None
                self.status('queued')
                self.state.offer(previous.source, previous.text, synthetic=previous.synthetic, retry=True)
            else:
                self.status('no_draft')

    def commands(self, read, *, console=False):
        pending = b''
        try:
            while not self.closed.is_set() and (chunk := read(4096)):
                frames = (pending + chunk).split(b'\n')
                pending = frames.pop()
                for line in frames:
                    if len(line) > 4096:
                        return
                    try:
                        data = json.loads(line)
                        if not console or isinstance(data, dict) and data.get('op') in (
                                'stop', 'configure', 'catalog', 'action', 'spoken_action', 'decide_action'):
                            self.command(data)
                    except (ValueError, RecursionError):
                        continue
                if len(pending) > 4096:
                    return
        finally:
            self.stop()

    def updates(self):
        previous = None
        while not self.closed.is_set():
            latest = self.actions.snapshot()
            if latest != previous:
                self.emit('actions', **latest)
                previous = latest
            if self.console and self.console.expired():
                self.status('console_left')
                self.stop()
            self.closed.wait(.15)

    def watch(self, chat, *, started):
        recent = deque(maxlen=256)
        try:
            while not self.closed.is_set() and chat.is_alive():
                for item in chat.get().sync_items():
                    if self.closed.is_set():
                        return
                    timestamp = getattr(item, 'timestamp', None)
                    now = int(time() * 1000)
                    if type(timestamp) is not int or not max(started, now - 12000) < timestamp <= now + 2000:
                        continue
                    identity = getattr(item, 'id', None)
                    if isinstance(identity, str):
                        key = blake2s(identity[:128].encode('utf-8', 'replace'), key=self.viewer_key, digest_size=12).digest()
                        if key in recent:
                            continue
                        recent.append(key)
                    raw = getattr(item, 'message', '')
                    viewer = getattr(getattr(item, 'author', None), 'channelId', '')
                    actor = blake2s((viewer[:128] if isinstance(viewer, str) else '').encode('utf-8', 'replace'),
                                    key=self.viewer_key, digest_size=12).hexdigest()
                    if self.console and not self.console.paired:
                        continue
                    if not self.actions.offer(raw, 'viewer', actor, stamp=timestamp) and (question := viewer_question(raw)):
                        if self.state.offer('viewer', question):
                            # Only a short-lived activity cue crosses into play, never the viewer's message.
                            intent = ('greet' if re.search('안녕|반가|인사', question) else
                                      'explore' if re.search('탐험|둘러|찾아', question) else 'attention')
                            self.emit('audience', intent=intent)
                self.closed.wait(.85)
        except Exception:
            self.emit('status', code='chat_error')
        finally:
            self.stop()  # A lost feed must not leave stale viewer motions enabled.

    def run(self, bridge, *, obs=None, voice=False, motion=None, automatic=False):
        if self.rehearsal and (obs is not None or voice or motion or automatic):
            raise ValueError('Rehearsal cannot reach an output device')
        while not self.closed.is_set():
            if not (turn := self.state.pick()):
                self.closed.wait(.08)
                continue
            output, emitting = '', False
            failure = None
            try:
                auto_reply = automatic and turn.source == 'viewer'
                if monotonic() - self.last_approved > 900:
                    self.history.clear()
                history = list(self.history) if turn.source == 'host' else []
                notices, blanks = [], []

                def notice(code):
                    notices.append(code)
                    if code == 'auto_retry':
                        self.status(code)

                activity, updated = self.play
                answer = candidate(bridge, turn, automatic=auto_reply, voice=voice,
                                   activity=activity if monotonic() - updated < 15 else '',
                                   notice=notice, history=history, no_visible=lambda: blanks.append(True),
                                   progress=lambda phase: self.progress(phase) if not turn.cancel.is_set() else None)
                if not answer or (auto_reply and signature(answer) in self.state.recent_output):
                    failure = ('empty' if not answer and len(blanks) == (2 if auto_reply else 1) else
                               notices[-1] if not answer and notices else 'no_draft')
                    continue
                if not auto_reply:
                    if not self.state.begin_review(turn):
                        continue
                    self.emit('draft', id=turn.reference, text=answer, source=turn.source)
                    decision = self.state.await_review(turn)
                    self.emit('draft_closed', id=turn.reference)
                    if decision != 'approve':
                        if not self.closed.is_set() and self.state.decision != 'cancel':
                            self.status('not_shared')
                        continue
                if turn.cancel.is_set():
                    continue
                if self.rehearsal:
                    self.emit('preview', text=answer)
                    if turn.source == 'host':
                        self.history.append({'user': turn.text, 'assistant': answer})
                        self.last_approved = monotonic()
                    self.status('rehearsed')
                    continue
                self.status('emitting')
                emitting, output = True, answer
                # Only text chosen for output can propose a gesture, still requiring action approval.
                self.actions.offer(answer, 'ua')
                if voice:
                    def caption(text):
                        if obs is not None and not turn.cancel.is_set():
                            obs.update_caption(text)

                    bridge.read_aloud(answer, motion=motion() if motion else None, caption=caption if obs else None,
                                      cancel=turn.cancel, approved_at=monotonic())
                elif obs is not None and not turn.cancel.is_set():
                    obs.update_obs_text('Answer Text', answer)
                if not turn.cancel.is_set():
                    if turn.source == 'host':
                        self.history.append({'user': turn.text, 'assistant': answer})
                        self.last_approved = monotonic()
                    self.status('sent' if voice or obs is not None else 'rehearsed')
            except InterruptedError:
                pass  # The cancel/stop control already reports why, never turn it into a retry.
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                if not turn.cancel.is_set():
                    failure = ('auto_output_error' if emitting else
                               ERROR_STATES.get(getattr(error, 'code', None), 'auto_generation_error'))
            finally:
                self.state.finish(output)
                if failure and not turn.cancel.is_set() and not self.closed.is_set():
                    can_retry = not emitting and (turn.source == 'host' or turn.synthetic)
                    self.retry_turn = turn if can_retry else None
                    self.status(failure, retry=can_retry)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('obs', 'voice', 'vts', 'auto', 'motion-only', 'rehearsal', 'console'):
        parser.add_argument('--' + flag, action='store_true')
    parser.add_argument('--video-id')
    args = parser.parse_args()
    if args.video_id and not re.fullmatch(r'[a-zA-Z0-9_-]{11}', args.video_id):
        parser.error('Invalid video ID')
    if (args.auto and (args.console or not (args.video_id and (args.obs or args.voice))) or
            args.rehearsal and (args.obs or args.voice or args.vts or args.video_id or args.motion_only) or
            args.motion_only and (not args.vts or args.obs or args.voice or args.video_id or args.console) or
            not (args.rehearsal or args.video_id or args.obs or args.voice or args.vts) or
            not args.motion_only and not os.getenv('NEWAI_SERVICE_TICKET')):
        parser.error('Invalid workbench mode')
    lock = Lock()

    def emit(event, **fields):
        frame = PREFIX + json.dumps({'event': event, **fields}, ensure_ascii=True, separators=(',', ':'))
        with lock:
            print(frame, flush=True)
            if session.console and event != 'audience':
                session.console.publish(event, fields)

    session = Session(emit, live=bool(args.video_id or args.voice or args.obs), motion_only=args.motion_only, rehearsal=args.rehearsal)
    fd = sys.stdin.fileno()
    Thread(target=session.commands, args=(lambda size: os.read(fd, size),), kwargs={'console': args.console}, daemon=True).start()
    monitor = Thread(target=session.updates, daemon=True)
    monitor.start()
    starting = 'start_model'
    try:
        with ExitStack() as stack:
            motion = obs = None
            if args.vts:
                strength = 0. if args.motion_only else STRENGTHS.get(os.getenv('NEWAI_VTS_IDLE'), 1.)
                motion = stack.enter_context(Motion(os.getenv('NEWAI_VTS_PORT', '8001'), strength=strength, reactor=session.reactor,
                                                     notice=lambda code, _: emit('motion', code=code)))
            if args.motion_only:
                session.closed.wait()
                return 0
            bridge = stack.enter_context(NewAIUABridge(rehearsal=not args.video_id, voice=args.voice))
            metadata = bridge.shared.request('ready', cancel=session.closed, progress=session.progress)
            if args.voice:
                if session.closed.is_set():
                    return 0
                bridge.prepare_voice()
            if session.closed.is_set():
                return 0
            if args.obs:
                starting = 'start_obs'
                obs = stack.enter_context(LocalOBS(os.getenv('NEWAI_OBS_PORT', '4455'), os.getenv('NEWAI_OBS_PASSWORD', ''),
                                                   os.getenv('NEWAI_OBS_SOURCE', 'Answer Text')))
                obs.check_source()
            if args.video_id:
                starting = 'chat_error'
                import pytchat

                started = int(time() * 1000)
                chat = pytchat.create(video_id=args.video_id, interruptable=False)
                stack.callback(chat.terminate)
            starting = 'start_error'
            if args.console:
                from ua_console_link import ConsoleLink
                session.console = stack.enter_context(ConsoleLink(session))
            emit('ready', automatic=args.auto, live=bool(args.video_id), remote=bool(metadata.get('remote')))
            if session.console:
                emit('pair', code=session.console.code)
            if args.video_id:
                Thread(target=session.watch, args=(chat,), kwargs={'started': started}, daemon=True).start()
            session.run(bridge, obs=obs, voice=args.voice, motion=motion.speech if motion else None, automatic=args.auto)
        return 0
    except (OSError, ValueError, RuntimeError, ImportError, subprocess.SubprocessError) as error:
        if session.closed.is_set():
            return 0
        emit('status', code=ERROR_STATES.get(error.code, starting) if isinstance(error, WorkbenchError) else starting)
        return 1
    finally:
        session.stop()
        monitor.join(.25)


if __name__ == '__main__':
    raise SystemExit(main())
