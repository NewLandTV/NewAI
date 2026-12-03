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


PREFIX = 'NEWAI_LIVE '


class Session:
    def __init__(self, emit, *, live=False, motion_only=False):
        self.emit = emit
        self.state = Schedule(output_gap=8 if live else 0)
        self.actions = ActionQueue()
        self.closed = Event()
        self.motion_only = motion_only
        self.reactor = ActionReactor(self.actions, catalog=self.catalog)
        self.viewer_key = token_bytes(16)  # Session-only, opaque scheduling key, never an event field.

    def catalog(self, model, keys, head):
        self.emit('catalog', model=model, keys=keys, head=head)

    def stop(self):
        self.closed.set()
        self.state.stop()
        self.actions.configure(False, False)

    def command(self, data):
        if not isinstance(data, dict) or self.closed.is_set():
            return
        op = data.get('op')
        if op == 'stop':
            self.stop()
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
        elif not self.motion_only and op == 'talk' and isinstance(data.get('text'), str):
            text = data['text'].strip()[:420]
            if not self.actions.offer(text, 'host'):
                self.state.offer('host', text)
        elif not self.motion_only and op == 'review' and isinstance(data.get('id'), str):
            self.state.choose('approve' if data.get('approve') is True else 'reject', data['id'])

    def commands(self, read):
        pending = b''
        try:
            while not self.closed.is_set() and (chunk := read(4096)):
                frames = (pending + chunk).split(b'\n')
                pending = frames.pop()
                for line in frames:
                    if len(line) > 4096:
                        return
                    try:
                        self.command(json.loads(line))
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
                    if not self.actions.offer(raw, 'viewer', actor, stamp=timestamp) and (question := viewer_question(raw)):
                        self.state.offer('viewer', question)
                self.closed.wait(.85)
        except Exception:
            self.emit('status', code='chat_error')
        finally:
            self.stop()  # A lost feed must not leave stale viewer motions enabled.

    def run(self, bridge, *, obs=None, voice=False, motion=None, automatic=False):
        while not self.closed.is_set():
            if not (turn := self.state.pick()):
                self.closed.wait(.08)
                continue
            output, emitting = '', False
            try:
                self.emit('status', code='generating')
                auto_reply = automatic and turn.source == 'viewer'
                answer = candidate(bridge, turn, automatic=auto_reply, voice=voice,
                                   notice=lambda code: self.emit('status', code=code))
                if not answer or not signature(answer) or signature(answer) in self.state.recent_output:
                    self.emit('status', code='no_draft')
                    continue
                if not auto_reply:
                    if not self.state.begin_review(turn):
                        continue
                    self.emit('draft', id=turn.reference, text=answer, source=turn.source)
                    decision = self.state.await_review(turn)
                    self.emit('draft_closed', id=turn.reference)
                    if decision != 'approve':
                        self.emit('status', code='not_shared')
                        continue
                if turn.cancel.is_set():
                    continue
                self.emit('status', code='emitting')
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
                    self.emit('status', code='sent' if voice or obs is not None else 'rehearsed')
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                if not turn.cancel.is_set():
                    self.emit('status', code='auto_output_error' if emitting else 'auto_generation_error')
            finally:
                self.state.finish(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('obs', 'voice', 'vts', 'auto', 'motion-only'):
        parser.add_argument('--' + flag, action='store_true')
    parser.add_argument('--video-id')
    args = parser.parse_args()
    if args.video_id and not re.fullmatch(r'[a-zA-Z0-9_-]{11}', args.video_id):
        parser.error('Invalid video ID')
    if (args.auto and not (args.video_id and (args.obs or args.voice)) or
            args.motion_only and (not args.vts or args.obs or args.voice or args.video_id) or
            not args.motion_only and not os.getenv('NEWAI_SERVICE_TICKET')):
        parser.error('Invalid workbench mode')
    lock = Lock()

    def emit(event, **fields):
        frame = PREFIX + json.dumps({'event': event, **fields}, ensure_ascii=True, separators=(',', ':'))
        with lock:
            print(frame, flush=True)

    session = Session(emit, live=bool(args.video_id or args.voice or args.obs), motion_only=args.motion_only)
    fd = sys.stdin.fileno()
    Thread(target=session.commands, args=(lambda size: os.read(fd, size),), daemon=True).start()
    monitor = Thread(target=session.updates, daemon=True)
    monitor.start()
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
            if args.obs:
                obs = stack.enter_context(LocalOBS(os.getenv('NEWAI_OBS_PORT', '4455'), os.getenv('NEWAI_OBS_PASSWORD', ''),
                                                   os.getenv('NEWAI_OBS_SOURCE', 'Answer Text')))
                obs.check_source()
            bridge = stack.enter_context(NewAIUABridge(rehearsal=not args.video_id, voice=args.voice))
            metadata = bridge.shared.request('ready', cancel=session.closed)
            if args.voice:
                bridge.prepare_voice()
            if session.closed.is_set():
                return 0
            if args.video_id:
                import pytchat

                started = int(time() * 1000)
                chat = pytchat.create(video_id=args.video_id, interruptable=False)
                stack.callback(chat.terminate)
            emit('ready', automatic=args.auto, live=bool(args.video_id), remote=bool(metadata.get('remote')))
            if args.video_id:
                Thread(target=session.watch, args=(chat,), kwargs={'started': started}, daemon=True).start()
            session.run(bridge, obs=obs, voice=args.voice, motion=motion.speech if motion else None, automatic=args.auto)
        return 0
    except (OSError, ValueError, RuntimeError, ImportError, subprocess.SubprocessError):
        if session.closed.is_set():
            return 0
        emit('status', code='start_error')
        return 1
    finally:
        session.stop()
        monitor.join(.25)


if __name__ == '__main__':
    raise SystemExit(main())
