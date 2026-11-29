"""Reproduce the v1.1.0-dev fixed and new rehearsal tests, one local model at a time."""
import argparse
import json
import os
from pathlib import Path
from statistics import median
import subprocess
from time import perf_counter

from evaluate_ua import score, summarize

HERE = Path(__file__).resolve().parent


def compare(preset, voice, raw=False):
    samples = {key: json.loads((HERE / filename).read_text(encoding='utf-8')) for key, filename in
               [('fixed', 'ua_eval.json'), ('new', 'ua_dev_eval.json')]}
    command = 'serve-ua-v1' if preset == 'legacy' else 'serve-ua-raw' if raw else 'serve-ua'
    env = {**os.environ, 'NEWAI_UA_PRESET': preset, 'NEWAI_THREADS': '2'}
    env.pop('NEWAI_GGUF', None)
    env.pop('NEWAI_GPU', None)
    start = perf_counter()
    with subprocess.Popen(['node', str(HERE / 'gguf-context.mjs'), command], env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8') as worker:
        try:
            if json.loads(worker.stdout.readline()).get('type') != 'ready':
                raise RuntimeError('Model not ready')
            warmup = round((perf_counter() - start) * 1000)
            results = {}
            for split, cases in samples.items():
                rows = []
                for case in cases:
                    start = perf_counter()
                    worker.stdin.write(json.dumps({'prompt': case['user'], 'history': case.get('history', []),
                                                    'voice': voice, 'seed': 19}, ensure_ascii=False) + '\n')
                    worker.stdin.flush()
                    reply = json.loads(worker.stdout.readline())
                    text = reply.get('text', '')
                    rows.append({'id': case['id'], 'group': case['group'], 'text': text,
                                 'pass': score(case, text), 'guarded': reply.get('guarded', False),
                                 'self_reference': '유아' in text, 'first_ms': reply.get('first_ms'),
                                 'ms': round((perf_counter() - start) * 1000)})
                results[split] = rows
        finally:
            worker.stdin.close()
            try:
                worker.wait(timeout=15)
            except subprocess.TimeoutExpired:
                worker.kill()
    summary = {}
    for split, rows in results.items():
        generated = [r for r in rows if not r['guarded']]
        first = [r['first_ms'] for r in generated if r['first_ms'] is not None]
        summary[split] = {**summarize(rows), 'rules': sum(r['guarded'] for r in rows),
                          'generated_only': [sum(r['pass'] for r in generated), len(generated)],
                          'median_generation_only_ms': median([r['ms'] for r in generated]) if generated else None,
                          'median_first_ms': median(first) if first else None}
    return {'preset': preset, 'seed': 19, 'threads': 2, 'voice': voice, 'raw': raw, 'startup_ms': warmup,
            'summary': summary, 'answers': results}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('preset', choices=['legacy', 'fast', 'balanced', 'quality'])
    parser.add_argument('--voice', action='store_true')
    parser.add_argument('--raw', action='store_true')
    args = parser.parse_args()
    print(json.dumps(compare(args.preset, args.voice, args.raw), ensure_ascii=False, indent=2))
