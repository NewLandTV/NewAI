// Comparison implementation only: the existing Node app delegates audio to Python.
const { performance } = require('node:perf_hooks');
const { createHash } = require('node:crypto');
const { createInterface } = require('node:readline');

function stereo(samples) {
    const output = Buffer.allocUnsafe(samples.length * 8);
    function put(value, i) {
        const code = Math.trunc(Math.min(32767, Math.max(-32768, Math.fround(value * 32767))));
        output.writeInt16LE(code, i);
        output.writeInt16LE(code, i + 2);
    }
    for (let i = 0; i < samples.length; i++) {
        put(samples[i], i * 8);
        put(i + 1 < samples.length ? Math.fround(Math.fround(samples[i] + samples[i+1]) * .5) : samples[i], i * 8 + 4);
    }
    return output;
}

function levels(pcm) {
    const result = [];
    for (let i = 0; i < pcm.length;) {
        const end = Math.min(i + 4800, pcm.length);
        const count = (end - i) / 2;
        let sum = 0;
        for (; i < end; i += 2) sum += pcm.readInt16LE(i) ** 2;
        result.push(Math.min(1, Math.max(0, (Math.sqrt(sum / count) - 150) / 5100)));
    }
    return result;
}

function sample(fn, count) {
    for (let i = 0; i < 12; i++) fn();
    return Array.from({ length: count }, () => {
        const start = performance.now();
        fn();
        return performance.now() - start;
    });
}

console.log(JSON.stringify({ ready: true, rss: process.memoryUsage.rss() }));
const lines = createInterface({ input: process.stdin });
lines.on('line', line => {
    const { samples, count } = JSON.parse(line);
    const raw = Buffer.from(samples, 'base64');
    const waveform = Float32Array.from({ length: raw.length / 4 }, (_, i) => raw.readFloatLE(i * 4));
    const pcm = stereo(waveform);
    console.log(JSON.stringify({ sha256: createHash('sha256').update(pcm).digest('hex'), levels: levels(pcm),
        stereo: sample(() => stereo(waveform), count), rms: sample(() => levels(pcm), count),
        peak_rss: process.resourceUsage().maxRSS * 1024, rss: process.memoryUsage.rss() }));
});
