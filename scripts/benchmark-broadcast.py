"""Measure a local, preinstalled GGUF without training or touching broadcaster settings."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter, sleep


def request(ticket, op, **fields):
    started = fields.pop('started', None)
    phases = {}
    since = perf_counter()
    connection = HTTPConnection('127.0.0.1', ticket['port'], timeout=150)
    try:
        connection.request('POST', '/' + op, json.dumps(fields), {'Authorization': 'Bearer ' + ticket['key']})
        with connection.getresponse() as response:
            if response.getheader('Content-Type') == 'application/x-ndjson':
                while (payload := json.loads(response.readline())).get('state'):
                    phases.setdefault(payload['state'], perf_counter() - since)
                    if started and payload['state'] == 'processing':
                        started.set()
            else:
                payload = json.loads(response.read())
        if 'value' not in payload:
            raise RuntimeError(payload.get('error'))
        return perf_counter() - since, payload['value'], phases
    finally:
        connection.close()


def measure(root):
    with TemporaryDirectory() as scratch:
        config, ticket = Path(scratch) / 'config.json', Path(scratch) / 'ticket'
        config.write_text(json.dumps({'preset': 'fast', 'agents': [], 'discord_agent': 'ua', 'broadcast_agent': 'ua'}))
        start = perf_counter()
        command = ['node', str(root / 'model/workbench-service.mjs'), '--serve', str(config), str(ticket)]
        with subprocess.Popen(command, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as service:
            try:
                while perf_counter() - start < 12 and service.poll() is None:
                    try:
                        info = json.loads(ticket.read_text(encoding='utf-8'))
                        break
                    except (FileNotFoundError, ValueError):
                        sleep(.02)
                else:
                    raise RuntimeError('Local workbench service did not start')
                startup = perf_counter() - start
                warm, _, _ = request(info, 'ready', client='broadcast', progress=True)
                first, draft, phases = request(info, 'answer', client='broadcast', source='host', progress=True, broadcast='first',
                                               prompt='테스트 방송에 어울리는 첫 인사를 한 문장으로 해 주세요.')
                if not draft:
                    raise RuntimeError('No visible draft')
                active = Event()
                with ThreadPoolExecutor(max_workers=2) as pool:
                    scene = pool.submit(request, info, 'answer', client='smd', progress=True, started=active,
                                        model={'provider': 'builtin', 'id': 'fast'}, scene='가상의 공방',
                                        prompt='공방에서 지을 블록 집 계획을 서로 다른 세 단계로 설명해 주세요.')
                    if not active.wait(10):
                        raise RuntimeError('The concurrent turn did not start')
                    ready_while_busy = pool.submit(request, info, 'ready', client='broadcast', progress=True)
                    current, _, _ = ready_while_busy.result()
                    scene_time, _, _ = scene.result()
                return {'service_s': startup, 'cold_model_s': warm, 'first_draft_s': first, 'first_queue_s': phases.get('queued'),
                        'background_turn_s': scene_time, 'same_model_ready_while_busy_s': current, 'draft': draft}
            finally:
                service.stdin.close()
                try:
                    service.wait(3)
                except subprocess.TimeoutExpired:
                    service.kill()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('roots', nargs='+', type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    for path in args.roots:
        print(json.dumps({'root': path.name, **measure(path)}, ensure_ascii=False), flush=True)
