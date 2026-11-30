import { createServer } from 'node:http';
import { randomBytes, timingSafeEqual } from 'node:crypto';
import { access, readFile, mkdir, writeFile, unlink } from 'node:fs/promises';
import { dirname } from 'node:path';
import { openModel, modelPath } from './gguf-context.mjs';
import runtime from '../local-model.js';

const { LocalSpeech } = runtime;
const channelField = { discord: 'discord_agent', 'ai-project': 'ai_agent', broadcast: 'broadcast_agent' };
const ua = { id: 'ua', name: '유아(U.A.)', preset: 'quality', instructions: '', voice: true };
const fault = code => Object.assign(new Error(code), { code });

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

export function core(config, { load = async preset => {
    const path = modelPath(preset);
    try { await access(path); } catch { throw fault('MODEL_FILES'); }
    return openModel(path, { agentProfiles: true });
}, speechFactory = () => new LocalSpeech(), observe = () => {} } = {}) {
    const agents = new Map([['ua', { ...ua, preset: config.preset }], ...config.agents.map(agent => [agent.id, agent])]);
    const modelLane = lane(), speechLane = lane();
    let model, preset, speech, warmed = false;
    function resolve(input) {
        const { client } = input;
        const id = client === 'preview' ? input.agent : Object.hasOwn(channelField, client) && config[channelField[client]];
        if (!agents.has(id)) throw fault('AGENT');
        return agents.get(id);
    }
    return {
        async run(op, input) {
            const agent = resolve(input);
            if (op === 'ready' || op === 'answer') return modelLane(async () => {
                if (input.signal?.aborted) throw fault('CANCELLED');
                if (preset !== agent.preset) {
                    if (model) await model.close();
                    model = undefined;
                    preset = undefined;
                    model = await load(agent.preset);
                    preset = agent.preset;
                }
                if (op === 'ready') return { persona: agent.id === 'ua' ? 'ua' : 'context' };
                const broadcast = input.client === 'broadcast' ? input.broadcast : undefined;
                if (input.signal?.aborted) throw fault('CANCELLED');
                const output = await model.answer({ prompt: input.prompt, signal: input.signal,
                    history: input.client === 'broadcast' ? [] : input.history,
                    voice: agent.voice && input.voice === true, broadcast,
                    agentPersona: agent.id === 'ua' ? 'dev' : false,
                    instructions: agent.id === 'ua' ? '' : `${agent.name}. ${agent.instructions}` });
                if (output.timed_out) throw fault('TIMEOUT');
                if (Number.isInteger(output.generation_ms)) observe(output.generation_ms);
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
        close() { speech?.close(); },
    };
}

export function listener(engine, key) {
    const secret = Buffer.from(`Bearer ${key}`);
    const known = new Set(['MODEL_FILES', 'TIMEOUT', 'BUSY', 'AGENT', 'INVALID', 'VOICE_FILES', 'VOICE_TOOLS',
        'VOICE_WARM', 'VOICE_STT_AUDIO', 'VOICE_STT', 'VOICE_TTS', 'RUNTIME_EXIT', 'RUNTIME_START']);
    return createServer(async (req, res) => {
        const send = (status, payload) => res.writeHead(status, { 'Content-Type': 'application/json',
            'Cache-Control': 'no-store', Connection: 'close' }).end(JSON.stringify(payload));
        const auth = Buffer.from(req.headers.authorization || '');
        if (auth.length !== secret.length || !timingSafeEqual(auth, secret)) return send(401, { error: 'AUTH' });
        if (req.method !== 'POST' || !['/ready', '/answer', '/warm', '/stt', '/tts'].includes(req.url))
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
        observe: ms => { if (process.env.NEWAI_LOG === 'debug') console.log(`NEWAI_MODEL_MS ${ms}`); },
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
        engine.close();
        await unlink(ticketPath).catch(() => {});
        process.exit(0);
    };
    process.on('SIGINT', end);
    process.on('SIGTERM', end);
    process.stdin.resume();
    process.stdin.on('end', end); // Parent workbench owns the service's lifetime.
}

if (process.argv[2] === '--serve') main(process.argv[3], process.argv[4]).catch(() => process.exit(1));
