"""Measure the local voice runtime without chat, devices or output; one JSON line per checkout.

  python scripts/benchmark-voice.py [--listen] <folder> [<folder> ...]     through the workbench service
  python scripts/benchmark-voice.py --playback <folder> [<folder> ...]     a spoken two-sentence answer, start to end
  python scripts/benchmark-voice.py --standalone <folder> [<folder> ...]   the layout used without the workbench

Pass an older checkout next to this one to compare versions on the same computer. Run it with the Python that has the
voice packages installed; that interpreter also runs the service's voice runtime.
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

SENTENCES = ('안녕하세요, 오늘은 날씨가 좋네요.', '같이 마인크래프트에서 집을 지어 볼까요?')
ROUNDS = 3
PLAYBACK_ROUNDS = 5


def request(info, op, **fields):
    started = perf_counter()
    connection = HTTPConnection('127.0.0.1', info['port'], timeout=300)
    try:
        connection.request('POST', '/' + op, json.dumps({'client': 'broadcast', **fields}), {'Authorization': 'Bearer ' + info['key']})
        with connection.getresponse() as response:
            payload = json.loads(response.read())
    finally:
        connection.close()
    if 'value' not in payload:
        raise RuntimeError(payload.get('error'))
    return perf_counter() - started, payload['value']


def voice_rss_mib(parent):
    """Resident memory of the voice processes below `parent`, or None where `ps` is not available."""
    try:
        listing = subprocess.run(['ps', '-eo', 'pid=,ppid=,rss=,args='], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    children = {}
    for line in listing.splitlines():
        pid, ppid, rss, args = line.split(None, 3)
        children.setdefault(int(ppid), []).append((int(pid), int(rss), args))
    total, pending = 0, [parent]
    while pending:
        for pid, rss, args in children.get(pending.pop(), []):
            pending.append(pid)
            if 'speech_runtime.py' in args:
                total += rss
    return round(total / 1024)


class Silent:
    """Takes the sound the way the audio player does, and makes none."""
    observe = estimate = None

    def start(self): pass

    def write(self, pcm): pass

    def finish(self): pass

    def stop(self): pass


def playback(info):
    """This checkout's scheduler (`play_approved`) speaking through the service under test."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integrations/ai-project'))
    from ua_speech import play_approved

    def synth(text):
        return base64.b64decode(request(info, 'tts', text=text)[1], validate=True)

    rounds = [play_approved(' '.join(SENTENCES), synth, Silent(), parallel=synth) for _ in range(PLAYBACK_ROUNDS)]
    return {'first_sound_s': statistics.median(item['first_ms'] for item in rounds) / 1000,
            'last_chunk_handed_over_s': statistics.median(item['total_ms'] for item in rounds) / 1000}


def through_service(root, listen, flow):
    with TemporaryDirectory() as scratch:
        config, ticket = Path(scratch) / 'config.json', Path(scratch) / 'ticket'
        config.write_text(json.dumps({'preset': 'fast', 'agents': [], 'discord_agent': 'ua', 'broadcast_agent': 'ua'}))
        command = ['node', str(root / 'model/workbench-service.mjs'), '--serve', str(config), str(ticket)]
        env = {**os.environ, 'NEWAI_PYTHON': sys.executable}
        with subprocess.Popen(command, cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL) as service:
            try:
                start = perf_counter()
                while not ticket.exists() or not ticket.read_text(encoding='utf-8'):
                    if perf_counter() - start > 12 or service.poll() is not None:
                        raise RuntimeError('Local workbench service did not start')
                    sleep(.02)
                info = json.loads(ticket.read_text(encoding='utf-8'))
                warm, _ = request(info, 'warm', **({'listen': True} if listen else {}))
                if flow:
                    return {'warm_s': warm, **playback(info)}
                rss_warm = voice_rss_mib(service.pid)
                single = [request(info, 'tts', text=SENTENCES[0])[0] for _ in range(ROUNDS)]
                first_done, both_done = [], []
                for _ in range(ROUNDS):
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        begun = perf_counter()
                        # Asked in the order a listener hears them: the first sentence, then the one prepared beside it.
                        jobs = [pool.submit(request, info, 'tts', text=text) for text in SENTENCES]
                        jobs[0].result()
                        first_done.append(perf_counter() - begun)
                        pcm = jobs[1].result()[1]
                        both_done.append(perf_counter() - begun)
                rss_speaking = voice_rss_mib(service.pid)
                recognised = [request(info, 'stt', pcm=pcm)[0] for _ in range(2)]
                return {'warm_s': warm, 'rss_after_warm_mib': rss_warm, 'one_sentence_s': statistics.median(single),
                        'two_sentences_first_done_s': statistics.median(first_done),
                        'two_sentences_both_done_s': statistics.median(both_done), 'rss_after_speaking_mib': rss_speaking,
                        'first_recognition_s': recognised[0], 'second_recognition_s': recognised[1],
                        'rss_after_recognition_mib': voice_rss_mib(service.pid)}
            finally:
                service.stdin.close()
                try:
                    service.wait(3)
                except subprocess.TimeoutExpired:
                    service.kill()


def standalone(root):
    script = root / 'model/speech_runtime.py'
    one_process = '--workers' in script.read_text(encoding='utf-8')
    layout = [['--tts-only', '--threads', '1', '--workers', '2']] if one_process else [['--tts-only', '--threads', '1']] * 2
    runtimes = []

    def send(runtime, message):
        runtime.stdin.write(json.dumps(message, ensure_ascii=False) + '\n')
        runtime.stdin.flush()

    try:
        start = perf_counter()
        for args in layout:
            runtimes.append(subprocess.Popen([sys.executable, '-u', str(script), *args], cwd=root, stdin=subprocess.PIPE,
                                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding='utf-8', text=True, bufsize=1))
            json.loads(runtimes[-1].stdout.readline())
        ready = perf_counter() - start
        for runtime in runtimes:
            send(runtime, {'operation': 'warm'})
            if json.loads(runtime.stdout.readline()).get('error'):
                raise RuntimeError('The voice runtime did not warm up')
        warm = perf_counter() - start - ready
        rss_warm = voice_rss_mib(os.getpid())
        pairs = []
        for number in range(ROUNDS):
            begun = perf_counter()
            if one_process:
                for offset, text in enumerate(SENTENCES):
                    send(runtimes[0], {'operation': 'tts', 'text': text, 'id': number * 2 + offset + 1})
                replies = [json.loads(runtimes[0].stdout.readline()) for _ in SENTENCES]
            else:
                for runtime, text in zip(runtimes, SENTENCES):
                    send(runtime, {'operation': 'tts', 'text': text})
                replies = [json.loads(runtime.stdout.readline()) for runtime in runtimes]
            if any(reply.get('error') for reply in replies):
                raise RuntimeError('A synthesis failed')
            pairs.append(perf_counter() - begun)
        return {'processes': len(runtimes), 'ready_s': ready, 'warm_s': warm, 'rss_after_warm_mib': rss_warm,
                'two_sentences_s': statistics.median(pairs), 'rss_after_speaking_mib': voice_rss_mib(os.getpid())}
    finally:
        for runtime in runtimes:
            runtime.kill()
            runtime.wait()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('roots', nargs='+', type=lambda value: Path(value).resolve())
    parser.add_argument('--standalone', action='store_true', help='Start the voice runtime the way the Ai-project bridge does without the workbench.')
    parser.add_argument('--playback', action='store_true', help='Measure a whole spoken answer: when the first sound is handed over and when the last chunk is.')
    parser.add_argument('--listen', action='store_true', help='Ask for recognition at the first warm-up, as a Discord voice connection does.')
    args = parser.parse_args()
    for path in args.roots:
        result = standalone(path) if args.standalone else through_service(path, args.listen, args.playback)
        print(json.dumps({'root': path.name, **{key: round(value, 2) if isinstance(value, float) else value for key, value in result.items()}},
                         ensure_ascii=False), flush=True)
