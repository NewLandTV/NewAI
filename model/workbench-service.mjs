import { createServer } from 'node:http';
import { randomBytes, timingSafeEqual } from 'node:crypto';
import { access, readFile, mkdir, writeFile, unlink } from 'node:fs/promises';
import { dirname } from 'node:path';
import { openModel, modelPath } from './gguf-context.mjs';
import { endpointModel, fault, selection } from './providers.mjs';
import runtime from '../local-model.js';

const { LocalSpeech } = runtime;
const channelField = { discord: 'discord_agent', 'ai-project': 'ai_agent', broadcast: 'broadcast_agent' };
const ua = { id: 'ua', name: '유아(U.A.)', preset: 'quality', instructions: '', voice: true };
const cudaErrors = new Set(['CUDA_INIT', 'CUDA_MEMORY', 'CUDA_LOAD', 'CUDA_RUNTIME']);

function lane(max = 4) {
    let tail = Promise.resolve(), pending = 0;
    return operation => {
        if (pending >= max) throw fault('BUSY');
        pending++;
        const done = tail.then(operation).finally(() => pending--);
        tail = done.catch(() => {});
        return done;
    };
}

export async function loadBuiltin(preset, device) {
    const path = modelPath(preset);
    try { await access(path); } catch { throw fault('MODEL_FILES'); }
    return openModel(path, { agentProfiles: true, device });
}

export function core(config, { load = loadBuiltin, connect = endpointModel,
    speechFactory = () => new LocalSpeech(), observe = () => {}, deviceStatus = () => {} } = {}) {
    const agents = new Map([['ua', { ...ua, preset: config.preset, model: config.ua_model }], ...config.agents.map(agent => [agent.id, agent])]);
    const modelLane = lane(), speechLane = lane();
    let model, presetKey, fallback, speech, warmed = false;
    async function unload() {
        const previous = model;
        model = presetKey = fallback = undefined;
        if (previous) await previous.close();
    }
    async function builtin(spec, signal) {
        const key = JSON.stringify([spec.id, spec.device, spec.cpu_fallback]);
        if (key !== presetKey) {
            await unload();
            if (signal?.aborted) throw fault('CANCELLED');
            try { model = await load(spec.id, spec.device); } catch (error) {
                if (signal?.aborted) throw fault('CANCELLED');
                if (!spec.cpu_fallback || !cudaErrors.has(error.code)) throw error;
                model = await load(spec.id, 'cpu');
                fallback = error.code;
                deviceStatus({ device: 'cpu', fallback });
            }
            presetKey = key;
        }
        return key;
    }
    function resolve(input) {
        const { client } = input;
        const id = client === 'preview' ? input.agent : Object.hasOwn(channelField, client) && config[channelField[client]];
        if (!agents.has(id)) throw fault('AGENT');
        return agents.get(id);
    }
    return {
        async run(op, input) {
            const agent = resolve(input);
            if (['ready', 'answer', 'catalog'].includes(op)) return modelLane(async () => {
                if (input.signal?.aborted) throw fault('CANCELLED');
                const spec = selection(config, agent);
                const local = spec.type === 'builtin';
                const target = local ? undefined : connect(spec);
                if (op === 'catalog') return { provider: spec.name, model: spec.id, remote: !local && !spec.local,
                    ids: local ? ['fast', 'balanced', 'quality'] : await target.catalog(input.signal) };
                const key = local ? await builtin(spec, input.signal) : undefined;
                if (input.signal?.aborted) throw fault('CANCELLED');
                const status = () => ({ provider: spec.name, model: spec.id, remote: !local && !spec.local,
                    ...(local && { requested: spec.device, device: model.device ?? (fallback ? 'cpu' : spec.device),
                        gpu_layers: model.gpu_layers ?? 0, fallback: fallback ?? null }) });
                if (op === 'ready') return { persona: agent.id === 'ua' ? 'ua' : 'context', ...status(),
                    ...(local ? {} : { catalog: await target.ready(input.signal) }) };
                const broadcast = input.client === 'broadcast';
                const request = { prompt: input.prompt, signal: input.signal, history: broadcast ? [] : input.history,
                    voice: agent.voice && input.voice === true, broadcast: broadcast ? input.broadcast : undefined,
                    source: broadcast ? input.source : undefined,
                    agentPersona: agent.id === 'ua' ? 'dev' : false,
                    instructions: agent.id === 'ua' ? '' : `${agent.name}. ${agent.instructions}` };
                let output;
                try { output = await (local ? model : target).answer(request); } catch (error) {
                    if (!local || spec.device !== 'cuda' || fallback || !cudaErrors.has(error.code)) throw error;
                    await unload();
                    if (!spec.cpu_fallback || input.signal?.aborted) throw error;
                    model = await load(spec.id, 'cpu');
                    presetKey = key;
                    fallback = error.code;
                    deviceStatus(status());
                    if (input.signal?.aborted) throw fault('CANCELLED');
                    output = await model.answer(request);
                }
                if (input.signal?.aborted) throw fault('CANCELLED');
                if (output.timed_out) throw fault('TIMEOUT');
                if (Number.isInteger(output.generation_ms)) observe(output.generation_ms, status());
                return output.text;
            });
            if (!agent.voice) throw fault('VOICE_TOOLS');
            if (!['warm', 'stt', 'tts'].includes(op)) throw fault('INVALID');
            return speechLane(async () => {
                if (input.signal?.aborted) throw fault('CANCELLED');
                try {
                    speech ??= speechFactory();
                    if (op === 'warm') {
                        if (!warmed) await speech.warm();
                        warmed = true;
                        return true;
                    }
                    if (op === 'tts' && typeof input.text === 'string' && input.text.length <= 200)
                        return (await speech.synth(input.text)).toString('base64');
                    if (op === 'stt' && typeof input.pcm === 'string' && input.pcm.length <= 3_072_004 &&
                        input.pcm.length % 4 === 0 && /^[A-Za-z0-9+/]*={0,2}$/.test(input.pcm))
                        return speech.transcript(Buffer.from(input.pcm, 'base64'));
                    throw fault('INVALID');
                } catch (error) {
                    if (speech?.closed) { speech = undefined; warmed = false; }
                    throw error;
                }
            });
        },
        async close() { speech?.close(); await unload(); },
    };
}

export function listener(engine, key) {
    const secret = Buffer.from(`Bearer ${key}`);
    const known = new Set(['MODEL_FILES', 'TIMEOUT', 'BUSY', 'AGENT', 'INVALID', 'VOICE_FILES', 'VOICE_TOOLS',
        'VOICE_WARM', 'VOICE_STT_AUDIO', 'VOICE_STT', 'VOICE_TTS', 'RUNTIME_EXIT', 'RUNTIME_START', 'CANCELLED',
        ...cudaErrors, 'PROVIDER_CONFIG', 'PROVIDER_REMOTE', 'PROVIDER_KEY', 'PROVIDER_AUTH', 'PROVIDER_LIMIT',
        'PROVIDER_MODEL', 'PROVIDER_RESPONSE', 'PROVIDER_CONNECT']);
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
        try {
            const body = [];
            for await (const chunk of req) body.push(chunk);
            const input = JSON.parse(Buffer.concat(body));
            if (typeof input !== 'object' || !input || Array.isArray(input)) throw fault('INVALID');
            input.signal = cancel.signal;
            const value = await engine.run(req.url.slice(1), input);
            if (!cancel.signal.aborted) send(200, { value });
        } catch (error) {
            if (!cancel.signal.aborted) send(400, { error: known.has(error.code) ? error.code : 'MODEL_GENERATION' });
        }
    }).on('clientError', (_, socket) => socket.destroy());
}

async function main(configPath, ticketPath) {
    const engine = core(JSON.parse(await readFile(configPath, 'utf8')), {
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
}

if (process.argv[2] === '--serve') main(process.argv[3], process.argv[4]).catch(() => process.exit(1));
