import { createServer } from 'node:http';
import { randomBytes, timingSafeEqual } from 'node:crypto';
import { access, readFile, mkdir, writeFile, unlink } from 'node:fs/promises';
import { dirname } from 'node:path';
import { once } from 'node:events';
import { createInterface } from 'node:readline';
import { openModel, modelPath } from './gguf-context.mjs';
import { endpointModel, fault, providerSpec, selection } from './providers.mjs';
import runtime from '../local-model.js';

const { LocalSpeech, speechWorkers } = runtime;
const channelField = { discord: 'discord_agent', 'ai-project': 'ai_agent', broadcast: 'broadcast_agent', minecraft: 'broadcast_agent' };
const ua = { id: 'ua', name: '유아(U.A.)', preset: 'quality', instructions: '', voice: true };
const cudaErrors = new Set(['CUDA_INIT', 'CUDA_MEMORY', 'CUDA_LOAD', 'CUDA_RUNTIME']);

// Jobs run in arrival order, one at a time. A lane with `share` > 1 lets that many `shared` jobs overlap;
// any other job still runs alone.
function lane(max = 4, share = 1) {
    const pending = [];
    let running = 0, alone = false;
    const fits = job => !running || (job.shared && !alone && running < share);
    const next = () => {
        while (pending.length && fits(pending[0])) {
            const job = pending.shift();
            job.cleanup();
            running++;
            alone = !job.shared;
            Promise.resolve().then(job.operation).then(job.resolve, job.reject).finally(() => {
                running--;
                if (!job.shared) alone = false;
                next();
            });
        }
    };
    return (operation, signal, { wait, queued, shared = false } = {}) => {
        if (signal?.aborted) throw fault('CANCELLED');
        if (pending.length + running >= max) throw fault('BUSY');
        return new Promise((resolve, reject) => {
            let timer;
            const remove = code => {
                const i = pending.indexOf(job);
                if (i < 0) return;
                pending.splice(i, 1);
                job.cleanup();
                reject(fault(code));
                next();
            };
            const abort = () => remove('CANCELLED');
            const job = { operation, resolve, reject, shared, cleanup: () => {
                clearTimeout(timer);
                signal?.removeEventListener('abort', abort);
            } };
            pending.push(job);
            signal?.addEventListener('abort', abort, { once: true });
            if (pending[0] !== job || !fits(job)) {
                if (wait) timer = setTimeout(() => remove('BUSY'), wait);
                queued?.();
            }
            next();
        });
    };
}

export async function loadBuiltin(preset, device) {
    const path = modelPath(preset);
    try { await access(path); } catch { throw fault('MODEL_FILES'); }
    return openModel(path, { agentProfiles: true, device });
}

export function core(config, { load = loadBuiltin, connect = endpointModel, credentials = {},
    speechFactory = () => new LocalSpeech(), observe = () => {}, deviceStatus = () => {}, broadcastWait = 35_000,
    gameIdleMs = 300_000 } = {}) {
    const agents = new Map([['ua', { ...ua, preset: config.preset, model: config.ua_model }], ...config.agents.map(agent => [agent.id, agent])]);
    const modelLane = lane(), catalogLane = lane(), speechLane = lane(4, speechWorkers);
    let model, presetKey, fallback, speech, warmed = false, listening = false;
    let gameOnly = false, idleTimer;
    function retainShared() {
        clearTimeout(idleTimer);
        idleTimer = undefined;
        gameOnly = false;
    }
    function releaseAfterPlay() {
        if (!gameOnly || !model) return;
        clearTimeout(idleTimer);
        const timer = idleTimer = setTimeout(() => {
            // Dispose exclusively, never while another channel is using the weights.
            try {
                modelLane(async () => {
                    if (idleTimer === timer && gameOnly) await unload();
                }).catch(() => {});
            } catch { if (idleTimer === timer) releaseAfterPlay(); }
        }, gameIdleMs);
        timer.unref();
    }
    async function unload() {
        retainShared();
        const previous = model;
        model = presetKey = fallback = undefined;
        if (previous) await previous.close();
    }
    const modelKey = spec => JSON.stringify([spec.id, spec.device]);
    const resident = spec => model && modelKey(spec) === presetKey && (!fallback || spec.cpu_fallback);
    async function builtin(spec, input, quiet) {
        const { signal } = input;
        if (!resident(spec)) {
            input.onProgress?.('loading');
            await unload();
            if (signal?.aborted) throw fault('CANCELLED');
            try { model = await load(spec.id, spec.device); } catch (error) {
                if (signal?.aborted) throw fault('CANCELLED');
                if (!spec.cpu_fallback || !cudaErrors.has(error.code)) throw error;
                model = await load(spec.id, 'cpu');
                fallback = error.code;
                if (!quiet) deviceStatus({ device: 'cpu', fallback });
            }
            presetKey = modelKey(spec);
            gameOnly = input.client === 'minecraft';
        }
        if (input.client !== 'minecraft') retainShared();
    }
    function resolve(input) {
        const { client } = input;
        const id = client === 'preview' ? input.agent : Object.hasOwn(channelField, client) && config[channelField[client]];
        if (!agents.has(id)) throw fault('AGENT');
        return agents.get(id);
    }
    return {
        async run(op, input) {
            // Scene turns use their own snapshot; they never change a running integration's agent, model or history.
            const isolated = input.client === 'smd';
            const agent = isolated ? { ...ua, preset: config.preset, model: input.model } : resolve(input);
            if (['ready', 'answer', 'catalog'].includes(op)) {
                if (input.signal?.aborted) throw fault('CANCELLED');
                const name = input.model?.provider ?? 'builtin';
                const settings = isolated ? { providers: { [name]: input.connection } } : config;
                const spec = isolated && op === 'catalog' ? providerSpec(settings, name) : selection(settings, agent);
                const local = spec.type === 'builtin';
                const game = input.client === 'minecraft';
                if (game && op === 'ready' && local && !resident(spec)) {
                    return { persona: agent.id === 'ua' ? 'ua' : 'context', model: spec.id, remote: false, deferred: true };
                }
                if (input.client === 'ai-project' && input.local_only === true && !local && !spec.local)
                    throw fault('PROVIDER_REMOTE');
                const credential = isolated ? input.model_key ?? null : Object.hasOwn(credentials, spec.name) ? credentials[spec.name] : undefined;
                const target = local ? undefined : connect(spec, { credential });
                const status = () => ({ provider: spec.name, model: spec.id, remote: !local && !spec.local,
                    ...(local && { requested: spec.device, device: model.device ?? (fallback ? 'cpu' : spec.device),
                        gpu_layers: model.gpu_layers ?? 0, fallback: fallback ?? null }) });
                const metadata = () => ({ persona: agent.id === 'ua' ? 'ua' : 'context', ...status() });
                const processing = () => {
                    input.onStart?.();
                    input.onProgress?.('processing');
                };
                if (op === 'catalog') return { provider: spec.name, model: spec.id, remote: !local && !spec.local,
                    ids: local ? ['fast', 'balanced', 'quality'] : await catalogLane(async () => {
                        processing();
                        return target.catalog(input.signal);
                    }, input.signal) };
                if (op === 'ready' && !local) return catalogLane(async () => {
                    processing();
                    return { ...metadata(), catalog: await target.ready(input.signal) };
                }, input.signal);
                // Looking up already-resident metadata need not wait for an unrelated client's answer.
                if (op === 'ready' && resident(spec)) {
                    if (!game) retainShared();
                    processing(); return metadata();
                }
                const broadcast = input.client === 'broadcast';
                const answer = modelLane(async () => {
                    if (input.signal?.aborted) throw fault('CANCELLED');
                    if (local) await builtin(spec, input, isolated);
                    if (input.signal?.aborted) throw fault('CANCELLED');
                    processing();
                    if (op === 'ready') return metadata();
                    const request = { prompt: input.prompt, signal: input.signal,
                     ...(game && { game: true }),
                     history: isolated || (broadcast && input.source !== 'host') ? [] : input.history,
                     voice: agent.voice && input.voice === true, broadcast: broadcast ? input.broadcast : undefined,
                    source: broadcast ? input.source : undefined,
                    ...(isolated && { privateScene: true, scene: typeof input.scene === 'string' ? input.scene.slice(0, 360) : '' }),
                    agentPersona: agent.id === 'ua' ? 'dev' : false,
                    instructions: agent.id === 'ua' ? '' : `${agent.name}. ${agent.instructions}` };
                    let output;
                    try { output = await (local ? model : target).answer(request); } catch (error) {
                        if (!local || spec.device !== 'cuda' || fallback || !cudaErrors.has(error.code)) throw error;
                        const exclusive = gameOnly;
                        await unload();
                        if (!spec.cpu_fallback || input.signal?.aborted) throw error;
                        input.onProgress?.('loading');
                        model = await load(spec.id, 'cpu');
                        presetKey = modelKey(spec);
                        gameOnly = exclusive;
                        fallback = error.code;
                        if (!isolated) deviceStatus(status());
                        if (input.signal?.aborted) throw fault('CANCELLED');
                        input.onProgress?.('processing');
                        output = await model.answer(request);
                    }
                    if (input.signal?.aborted) throw fault('CANCELLED');
                    if (output.timed_out) throw fault('TIMEOUT');
                    if (broadcast && !output.text?.trim()) throw fault('EMPTY_ANSWER');
                    if (isolated) return { text: output.text, generated: !output.guarded, ...status() };
                    if (Number.isInteger(output.generation_ms)) observe(output.generation_ms, status());
                    return output.text;
                }, input.signal, { wait: broadcast ? broadcastWait : undefined, queued: () => input.onProgress?.('queued') });
                return game && local ? answer.finally(releaseAfterPlay) : answer;
            }
            if (!agent.voice) throw fault('VOICE_TOOLS');
            if (!['warm', 'stt', 'tts'].includes(op)) throw fault('INVALID');
            return speechLane(async () => {
                if (input.signal?.aborted) throw fault('CANCELLED');
                input.onStart?.();
                try {
                    speech ??= speechFactory();
                    if (op === 'warm') {
                        // Recognition is loaded only when a client that listens asks for it.
                        const listen = input.listen === true;
                        if (!warmed || (listen && !listening)) await speech.warm(listen);
                        warmed = true;
                        listening ||= listen;
                        return true;
                    }
                    if (op === 'tts' && typeof input.text === 'string' && input.text.length <= 200) {
                        const pcm = await speech.synth(input.text);
                        if (input.signal?.aborted) throw fault('CANCELLED');
                        return pcm.toString('base64');
                    }
                    if (op === 'stt' && typeof input.pcm === 'string' && input.pcm.length <= 3_072_004 &&
                        input.pcm.length % 4 === 0 && /^[A-Za-z0-9+/]*={0,2}$/.test(input.pcm)) {
                        const transcript = await speech.transcript(Buffer.from(input.pcm, 'base64'));
                        if (input.signal?.aborted) throw fault('CANCELLED');
                        return transcript;
                    }
                    throw fault('INVALID');
                } catch (error) {
                    if (speech?.closed) { speech = undefined; warmed = listening = false; }
                    throw error;
                }
            }, input.signal, { shared: op === 'tts' });
        },
        async close() { speech?.close(); await unload(); },
    };
}

export function listener(engine, key) {
    const secret = Buffer.from(`Bearer ${key}`);
    const known = new Set(['MODEL_FILES', 'TIMEOUT', 'BUSY', 'AGENT', 'INVALID', 'VOICE_FILES', 'VOICE_TOOLS',
        'VOICE_WARM', 'VOICE_STT_AUDIO', 'VOICE_STT', 'VOICE_TTS', 'RUNTIME_EXIT', 'RUNTIME_START', 'CANCELLED',
        ...cudaErrors, 'PROVIDER_CONFIG', 'PROVIDER_REMOTE', 'PROVIDER_KEY', 'PROVIDER_AUTH', 'PROVIDER_LIMIT',
        'PROVIDER_MODEL', 'PROVIDER_RESPONSE', 'PROVIDER_CONNECT', 'EMPTY_ANSWER']);
    return createServer(async (req, res) => {
        const send = (status, payload) => res.writeHead(status, { 'Content-Type': 'application/json',
            'Cache-Control': 'no-store', Connection: 'close' }).end(JSON.stringify(payload));
        const auth = Buffer.from(req.headers.authorization || '');
        if (auth.length !== secret.length || !timingSafeEqual(auth, secret)) return send(401, { error: 'AUTH' });
        if (req.method !== 'POST' || !['/ready', '/answer', '/catalog', '/warm', '/stt', '/tts'].includes(req.url))
            return send(404, { error: 'INVALID' });
        const limit = req.url === '/stt' ? 3_080_000 : 16_384;
        if (!/^\d+$/.test(req.headers['content-length'] || '') || Number(req.headers['content-length']) > limit)
            return send(413, { error: 'INVALID' });
        const cancel = new AbortController();
        res.on('close', () => { if (!res.writableEnded) cancel.abort(); });
        let streaming = false;
        const finish = (status, payload) => {
            if (cancel.signal.aborted) return;
            if (streaming) res.end(`${JSON.stringify(payload)}\n`);
            else send(status, payload);
        };
        try {
            const body = [];
            for await (const chunk of req) body.push(chunk);
            const input = JSON.parse(Buffer.concat(body));
            if (typeof input !== 'object' || !input || Array.isArray(input)) throw fault('INVALID');
            input.signal = cancel.signal;
            delete input.onStart; // Only the listener supplies callbacks, not request bodies.
            delete input.onProgress;
            if (['smd', 'broadcast', 'preview'].includes(input.client) && input.progress === true && ['/ready', '/answer'].includes(req.url)) {
                res.writeHead(200, { 'Content-Type': 'application/x-ndjson', 'Cache-Control': 'no-store', Connection: 'close' });
                res.flushHeaders();
                streaming = true;
                const progress = state => { if (!cancel.signal.aborted) res.write(`${JSON.stringify({ state })}\n`); };
                if (input.client === 'smd') input.onStart = () => progress('processing');
                else input.onProgress = progress;
            }
            const value = await engine.run(req.url.slice(1), input);
            finish(200, { value });
        } catch (error) {
            finish(400, { error: known.has(error.code) ? error.code : 'MODEL_GENERATION' });
        }
    }).on('clientError', (_, socket) => socket.destroy());
}

async function main(config, ticketPath, credentials) {
    const engine = core(config, {
        credentials,
        observe: (ms, { device, fallback }) => {
            if (process.env.NEWAI_LOG === 'debug') console.log(`NEWAI_MODEL_MS ${ms}\nNEWAI_MODEL_DEVICE ${device || 'provider'} ${fallback || '-'}`);
        },
        deviceStatus: ({ device, fallback }) => console.log(`NEWAI_MODEL_DEVICE ${device} ${fallback}`),
    });
    const key = randomBytes(32).toString('hex');
    const server = listener(engine, key);
    server.maxConnections = 16;
    server.requestTimeout = 10_000;
    server.listen(0, '127.0.0.1');
    await new Promise((resolve, reject) => server.once('listening', resolve).once('error', reject));
    await mkdir(dirname(ticketPath), { recursive: true, mode: 0o700 });
    await writeFile(ticketPath, JSON.stringify({ port: server.address().port, key }), { flag: 'wx', mode: 0o600 });
    console.log('NEWAI_SERVICE_READY');
    let ending = false;
    const end = async () => {
        if (ending) return;
        ending = true;
        engine.close().catch(() => {});
        await unlink(ticketPath).catch(() => {});
        process.exit(0);
    };
    process.on('SIGINT', end);
    process.on('SIGTERM', end);
    process.stdin.resume();
    process.stdin.on('end', end); // Parent workbench owns the service's lifetime.
    if (process.stdin.readableEnded) await end();
}

async function serve(command, path, ticket) {
    if (command === '--serve') return main(JSON.parse(await readFile(path, 'utf8')), ticket);
    // The owner's process supplies a one-time validated snapshot and any session keys over stdin, not on disk.
    const lines = createInterface({ input: process.stdin, terminal: false });
    const [line] = await Promise.race([once(lines, 'line'), once(lines, 'close').then(() => [])]);
    lines.close();
    if (!line || line.length > 262_144 || process.stdin.readableEnded) throw fault('INVALID');
    const { config, credentials } = JSON.parse(line);
    return main(config, path, credentials);
}

if (['--serve', '--serve-stdin'].includes(process.argv[2])) serve(...process.argv.slice(2)).catch(() => process.exit(1));
