"""PCM microbenchmark; output includes every timing so claims can be recomputed."""
import argparse
import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
from time import perf_counter_ns


ROOT = Path(__file__).resolve().parents[1]


def ms():
    return perf_counter_ns() / 1e6


def exchange(process, item):
    process.stdin.write(json.dumps(item) + '\n')
    process.stdin.flush()
    return json.loads(process.stdout.readline())


def worker(core, np):
    use_cpp = '--cpp' in sys.argv
    lib = core.library() if use_cpp else None
    if use_cpp and not lib:
        raise SystemExit('Build the optional C++ library before measuring')
    print(json.dumps({'ready': True, 'peak': peak()}), flush=True)
    cached = None
    for line in sys.stdin:
        request = json.loads(line)
        if request.get('memory'):
            print(json.dumps({'peak': peak()}), flush=True)
            continue
        if request.get('reuse'):
            print(cached, flush=True)
            continue
        waveform = np.frombuffer(base64.b64decode(request['samples']), dtype='<f4')
        pcm = core.waveform_native(waveform, np, lib) if lib else core.waveform_numpy(waveform, np)
        if request['full']:
            value = base64.b64encode(pcm).decode('ascii')
        else:
            value = sha256(pcm).hexdigest()
        cached = json.dumps({'pcm': value})
        print(cached, flush=True)


def raw(fn, count):
    for _ in range(12):
        fn()
    values = []
    for _ in range(count):
        start = ms()
        fn()
        values.append(ms() - start)
    return values


def paired(left, right, count):
    for _ in range(12):
        left()
        right()
    values = {'python': [], 'cpp': []}
    order = [('python', left), ('cpp', right)]
    for i in range(count):
        for key, fn in order[::(-1 if i % 2 else 1)]:
            start = ms()
            fn()
            values[key].append(ms() - start)
    return values


def report(values):
    return {'median_ms': statistics.median(values), 'p95_ms': sorted(values)[(len(values)*95 + 99)//100 - 1],
            'raw_ms': [round(value, 6) for value in values]}


def process_env():
    # Keep the requested thread count independent of the caller's local configuration.
    return dict(os.environ, OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1')


def peak():
    if sys.platform == 'win32':
        return None
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == 'darwin' else 1024)


def main():
    started = ms()
    sys.path[:0] = [str(ROOT / 'model'), str(ROOT / 'integrations/ai-project')]
    import numpy as np
    import pcm_core as core
    from ua_vts import python_pcm_levels
    if '--worker' in sys.argv:
        worker(core, np)
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repeats', type=int, default=40)
    args = parser.parse_args()
    startup = {'parent_python_import_ms': ms() - started}
    start = ms()
    lib = core.library()
    if not lib:
        raise SystemExit('Build native/build before benchmarking')
    startup['cpp_load_ms'] = ms() - start
    processes = {}
    workloads = {}
    try:
        commands = {'node': ['node', str(ROOT / 'scripts/pcm-node-baseline.cjs')],
                    'worker_python': [sys.executable, __file__, '--worker'],
                    'worker_cpp': [sys.executable, __file__, '--worker', '--cpp']}
        starts = {name: [] for name in commands}
        start_memory = {}
        for i in range(7):
            for name in list(commands)[::(-1 if i % 2 else 1)]:
                start = ms()
                process = subprocess.Popen(commands[name], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           encoding='utf-8', env=process_env())
                ready = json.loads(process.stdout.readline())
                assert ready['ready']
                starts[name].append(ms() - start)
                if i == 6:
                    processes[name] = process
                    start_memory[name] = ready.get('peak', ready.get('rss'))
                else:
                    process.stdin.close()
                    process.wait(timeout=10)
                    process.stdout.close()
        startup['cold_process'] = {name: report(values) for name, values in starts.items()}
        for frames in (480, 48_000, 240_000):
            x = np.arange(frames, dtype=np.int64)
            waveform = ((((x * 17_711 + 93) % 65_521) - 32_760) / (2**(14 + (x//600)%5))).astype('<f4')
            pcm = core.waveform_numpy(waveform, np)
            reference = list(python_pcm_levels(pcm, .025))
            encoded = base64.b64encode(waveform.tobytes()).decode('ascii')
            digest = sha256(pcm).hexdigest()
            assert pcm == core.waveform_native(waveform, np, lib)
            assert np.allclose(reference, list(core.levels(pcm, 2400)), rtol=0, atol=1e-12)
            node = exchange(processes['node'], {'samples': encoded, 'count': args.repeats})
            assert digest == node['sha256'] and np.allclose(reference, node['levels'], rtol=0, atol=1e-12)
            operations = {'stereo': paired(lambda: core.waveform_numpy(waveform, np), lambda: core.waveform_native(waveform, np, lib), args.repeats),
                          'rms': paired(lambda: list(python_pcm_levels(pcm, .025)), lambda: list(core.levels(pcm, 2400)), args.repeats)}
            for key in operations:
                operations[key]['node_fixture'] = node[key]
            request = {'samples': encoded, 'full': True}
            expected = base64.b64encode(pcm).decode('ascii')
            for name in ('worker_python', 'worker_cpp'):
                assert exchange(processes[name], request)['pcm'] == expected
            operations['pcm_jsonl_roundtrip'] = paired(lambda: exchange(processes['worker_python'], request),
                                                       lambda: exchange(processes['worker_cpp'], request), args.repeats)
            cached_request = {'samples': encoded, 'reuse': True}
            assert exchange(processes['worker_python'], cached_request)['pcm'] == expected
            operations['pcm_jsonl_roundtrip']['cached_reply_wire_control'] = raw(
                lambda: exchange(processes['worker_python'], cached_request), args.repeats)
            workloads[str(frames/24000)] = {'frames_24khz': frames, 'pcm_sha256': digest,
                'node_fixture_peak_rss_bytes': node['peak_rss'], 'node_fixture_rss_bytes': node['rss'],
                'worker_peak_rss_bytes': {name: exchange(processes[name], {'memory': True})['peak']
                                          for name in ('worker_python', 'worker_cpp')},
                'measurements': {op: {name: report(timings) for name, timings in versions.items()}
                                 for op, versions in operations.items()}}
    finally:
        for process in processes.values():
            process.stdin.close()
            process.wait(timeout=10)
            process.stdout.close()
    cpuinfo = Path('/proc/cpuinfo')
    cpu = next((line.split(':', 1)[1].strip() for line in cpuinfo.read_text().splitlines() if line.startswith('model name')), '') if cpuinfo.is_file() else platform.processor()
    print(json.dumps({'platform': platform.platform(), 'cpu': cpu, 'python': platform.python_version(), 'numpy': np.__version__,
                      'node': subprocess.check_output(['node', '--version'], text=True).strip(),
                      'cpu_affinity': len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else None,
                      'warmup': 12, 'repeats': args.repeats, 'startup': startup,
                      'startup_rss_bytes': start_memory,
                      'python_both_backends_peak_rss_bytes': peak(), 'workloads': workloads}, indent=2))


if __name__ == '__main__':
    main()
