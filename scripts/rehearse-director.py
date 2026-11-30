"""CPU rehearsal through the actual console and service; only fictional test material."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic


ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / 'integrations/ai-project'
sys.path.insert(0, str(HERE))
from newai_ua_bridge import NewAIUABridge
from ua_setup import normalize, runtime_env


def stop(proc):
    if proc.stdin and not proc.stdin.closed:
        proc.stdin.close()
    try:
        proc.wait(3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(4)


def main(preset):
    with TemporaryDirectory(prefix='newai-director-') as tmp, ExitStack() as stack:
        path = Path(tmp)
        ticket, config, selections = (path / name for name in ('service.session', 'workbench.json', 'fiction.jsonl'))
        settings = normalize({'preset': preset})
        config.write_text(json.dumps(settings), encoding='utf-8')
        env = runtime_env(settings) | {'NEWAI_PYTHON': sys.executable, 'NEWAI_SERVICE_TICKET': str(ticket)}
        log = dict(stdout=subprocess.PIPE, stdin=subprocess.PIPE, text=True, encoding='utf-8', cwd=ROOT, env=env)
        service = subprocess.Popen(['node', str(ROOT / 'model/workbench-service.mjs'), '--serve', str(config), str(ticket)], **log)
        stack.callback(stop, service)

        def track(proc):
            inbox = Queue()
            def read():
                for line in proc.stdout:
                    text = line.rstrip()
                    print(text, flush=True)
                    inbox.put(text)
                inbox.put(None)
            Thread(target=read, daemon=True).start()
            return inbox

        def wait(inbox, *labels, seconds=130):
            deadline = monotonic() + seconds
            while True:
                line = inbox.get(timeout=max(.01, deadline - monotonic()))
                if line is None:
                    raise RuntimeError('Rehearsal closed before expected event')
                if any(label in line for label in labels):
                    return line

        wait(track(service), 'NEWAI_SERVICE_READY', seconds=10)
        os.environ['NEWAI_SERVICE_TICKET'] = str(ticket)
        with NewAIUABridge(root=ROOT) as probe:
            import base64
            pcm = base64.b64decode(probe.shared.request('tts', text='블록 도서관은 어떤 모습인가요?'), validate=True)
            from threading import Event
            transcript = probe.transcribe(pcm, Event())
            if not transcript or '도서관' not in transcript:
                raise RuntimeError('Synthetic speech was not recognized')
            print(json.dumps({'type': 'synthetic_stt', 'pcm_bytes': len(pcm), 'text': transcript}, ensure_ascii=False), flush=True)
            del pcm

        relay = subprocess.Popen([sys.executable, '-u', str(HERE / 'ua_broadcast.py'), '--director',
                                  '--idle-topic', '별빛이 들어오는 블록 도서관', '--idle-seconds', '15',
                                  '--evaluation', str(selections)], **log)
        stack.callback(stop, relay)
        inbox = track(relay)

        def send(line):
            relay.stdin.write(line + '\n')
            relay.stdin.flush()

        wait(inbox, '비공개 리허설')
        send('/viewer 우주 빵집의 이름을 한국어로 하나 지어 주세요.')
        wait(inbox, '[시청자] 답변 초안:')
        assert not selections.exists()
        send('/save-synthetic')
        wait(inbox, '가상 문답을 저장했어요.')
        send('물에 젖지 않는 블록 집 지붕 모양을 추천해 주세요.')
        wait(inbox, '[진행자] 답변 초안:')
        send('/reject')
        idle = wait(inbox, '[무입력 주제] 답변 초안:', '새로 제안할 문장이 없어요.', seconds=95)
        if '[무입력 주제]' in idle:
            send('/save-synthetic')
            wait(inbox, '가상 문답을 저장했어요.')
        send('/stop')
        assert relay.wait(10) == 0
        rows = [json.loads(line) for line in selections.read_text(encoding='utf-8').splitlines()]
        assert set(row['source'] for row in rows) == ({'viewer', 'idle'} if '[무입력 주제]' in idle else {'viewer'})
        print(json.dumps({'type': 'selection', 'rows': rows, 'stopped': True}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'quality')
