import { systemMessage, clean, dialog, publicText, policy } from './gguf-context.mjs';
import { shortUA, uaBoundary } from './ua-persona.mjs';

export const fault = code => Object.assign(new Error(code), { code });
const keyName = /^NEWAI_MODEL_KEY_[A-Z0-9_]{1,48}$/;
const providerName = /^[a-z][a-z0-9_-]{0,31}$/;
const modelId = /^[\w.][\w./:@-]{0,159}$/;
const geminiId = /^[a-zA-Z0-9][\w.-]{0,159}$/;
const official = { openai: 'https://api.openai.com/v1', gemini: 'https://generativelanguage.googleapis.com/v1beta' };

export function providerSpec(config, name) {
    if (name === 'builtin') return { name, type: name, local: true };
    if (typeof name !== 'string' || !providerName.test(name) || !Object.hasOwn(config.providers ?? {}, name))
        throw fault('PROVIDER_CONFIG');
    const entry = config.providers[name];
    if (!entry || !['ollama', 'openai-compatible', 'openai', 'gemini'].includes(entry.type) || typeof entry.url !== 'string' ||
        !/^https?:\/\/[\w.:[\]-]+(?:\/[\w.\/-]*)?$/i.test(entry.url) || entry.url.length > 300 ||
        (entry.key_env !== undefined && (typeof entry.key_env !== 'string' || !keyName.test(entry.key_env))) ||
        (entry.allow_remote !== undefined && typeof entry.allow_remote !== 'boolean') ||
        (entry.skip_catalog !== undefined && typeof entry.skip_catalog !== 'boolean')) throw fault('PROVIDER_CONFIG');
    let url;
    try { url = new URL(entry.url); } catch { throw fault('PROVIDER_CONFIG'); }
    if (url.username || url.password || url.search || url.hash || /(?:^|\/)\.{1,2}(?:\/|$)/.test(entry.url))
        throw fault('PROVIDER_CONFIG');
    const local = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(?=[:/]|$)/i.test(entry.url);
    const address = url.href.replace(/\/+$/, '');
    const cloud = Object.hasOwn(official, entry.type);
    if (cloud && (address !== official[entry.type] || entry.skip_catalog)) throw fault('PROVIDER_CONFIG');
    if (!local && (url.protocol !== 'https:' || entry.allow_remote !== true)) throw fault('PROVIDER_REMOTE');
    if (url.protocol === 'http:' && url.hostname === 'localhost') url.hostname = '127.0.0.1';
    return { name, type: entry.type, url: url.href.replace(/\/+$/, ''), local,
        key_env: entry.key_env, skip_catalog: entry.skip_catalog === true };
}

export function selection(config, agent) {
    const choice = agent.model === undefined ? {} : agent.model;
    if (!choice || typeof choice !== 'object' || Array.isArray(choice)) throw fault('PROVIDER_CONFIG');
    const name = choice.provider === undefined ? 'builtin' : choice.provider;
    if (name === 'builtin') {
        const { id = agent.preset, device = 'cpu', cpu_fallback = false } = choice;
        if (!['fast', 'balanced', 'quality'].includes(id) || !['cpu', 'cuda'].includes(device) ||
            typeof cpu_fallback !== 'boolean' || (cpu_fallback && device !== 'cuda')) throw fault('PROVIDER_CONFIG');
        return { name, type: name, id, device, cpu_fallback };
    }
    const spec = providerSpec(config, name);
    if (typeof choice.id !== 'string' || !(spec.type === 'gemini' ? geminiId : modelId).test(choice.id) ||
        'device' in choice || 'cpu_fallback' in choice)
        throw fault('PROVIDER_CONFIG');
    return { ...spec, id: choice.id };
}

export function endpointModel(spec, { request = fetch, env = process.env, credential,
    deadline = { ready: 7_000, text: 120_000, voice: 45_000 } } = {}) {
    const ollama = spec.type === 'ollama', gemini = spec.type === 'gemini';
    async function call(route, { payload, signal, timeout, catalog = false }) {
        const key = credential === undefined && spec.key_env ? env[spec.key_env] : credential;
        if ((spec.key_env || Object.hasOwn(official, spec.type) || key != null) &&
            (typeof key !== 'string' || !/^[\x21-\x7e]{1,4096}$/.test(key))) throw fault('PROVIDER_KEY');
        if (signal?.aborted) throw fault('CANCELLED');
        const timer = AbortSignal.timeout(timeout);
        const stop = signal ? AbortSignal.any([signal, timer]) : timer;
        try {
            const response = await request(spec.url + route, { method: payload ? 'POST' : 'GET', redirect: 'error',
                signal: stop, headers: { accept: 'application/json', ...(payload && { 'content-type': 'application/json' }),
                    ...(key && (gemini ? { 'x-goog-api-key': key } : { authorization: `Bearer ${key}` })) },
                ...(payload && { body: JSON.stringify(payload) }) });
            if (!response.ok) {
                await response.body?.cancel();
                if ([401, 403].includes(response.status)) throw fault('PROVIDER_AUTH');
                if (response.status === 429) throw fault('PROVIDER_LIMIT');
                if (catalog && !Object.hasOwn(official, spec.type) && [404, 405, 501].includes(response.status)) return null;
                if (response.status === 404) throw fault('PROVIDER_MODEL');
                throw fault('PROVIDER_RESPONSE');
            }
            const reader = response.body?.getReader();
            if (!reader) throw fault('PROVIDER_RESPONSE');
            const chunks = [];
            let bytes = 0;
            try {
                for (;;) {
                    const { value, done } = await reader.read();
                    if (done) break;
                    bytes += value.length;
                    if (bytes > 1_048_576) throw fault('PROVIDER_RESPONSE');
                    chunks.push(value);
                }
                try { return JSON.parse(Buffer.concat(chunks, bytes)); } catch { throw fault('PROVIDER_RESPONSE'); }
            } finally { await reader.cancel().catch(() => {}); }
        } catch (error) {
            if (signal?.aborted) throw fault('CANCELLED');
            if (timer.aborted) throw fault('TIMEOUT');
            if (typeof error.code === 'string' && error.code.startsWith('PROVIDER_')) throw error;
            throw fault('PROVIDER_CONNECT');
        }
    }
    return {
        async catalog(signal) {
            if (spec.skip_catalog) return null;
            if (gemini) {
                const ids = new Set();
                let token;
                const end = performance.now() + deadline.ready;
                for (let page = 0; page < 8; page++) {
                    const remaining = Math.floor(end - performance.now());
                    if (remaining <= 0) throw fault('TIMEOUT');
                    const query = new URLSearchParams({ pageSize: '100', ...(token && { pageToken: token }) });
                    const data = await call(`/models?${query}`, { signal, catalog: true, timeout: remaining });
                    if (!Array.isArray(data?.models) && data?.models !== undefined) throw fault('PROVIDER_RESPONSE');
                    for (const item of data?.models ?? []) {
                        if (typeof item?.name !== 'string' || !item.name.startsWith('models/') ||
                            !Array.isArray(item.supportedGenerationMethods) || !item.supportedGenerationMethods.includes('generateContent')) continue;
                        const id = item.name.slice(7);
                        if (geminiId.test(id)) ids.add(id);
                    }
                    token = data?.nextPageToken;
                    if (!token || ids.size >= 500) break;
                    if (typeof token !== 'string' || token.length > 2048) throw fault('PROVIDER_RESPONSE');
                }
                return [...ids].slice(0, 500);
            }
            const data = await call(ollama ? '/api/tags' : '/models', { signal, catalog: true, timeout: deadline.ready });
            if (data === null) return null;
            const models = ollama ? data?.models : data?.data;
            if (!Array.isArray(models)) throw fault('PROVIDER_RESPONSE');
            return [...new Set(models.map(item => ollama ? item?.model ?? item?.name : item?.id)
                .filter(id => typeof id === 'string' && modelId.test(id)))].slice(0, 500);
        },
        async ready(signal) {
            const ids = await this.catalog(signal);
            if (ids && !ids.includes(spec.id)) throw fault('PROVIDER_MODEL');
            return ids ? 'listed' : 'manual';
        },
        async answer(req) {
            const start = performance.now();
            const prompt = clean(req.prompt), history = dialog(req.history);
            if (!prompt) return { text: '' };
            const dev = req.agentPersona === 'dev';
            const guarded = (dev && uaBoundary(prompt, req.privateScene)) || policy(prompt, history, dev);
            if (guarded) return { text: guarded, guarded: true };
            const system = systemMessage(req.voice, req.agentPersona, req.broadcast, req.instructions, req.source, req.scene, req.privateScene);
            const messages = [{ role: 'system', content: system },
                ...history.flatMap(({ user, assistant }) => [{ role: 'user', content: user }, { role: 'assistant', content: assistant }]),
                { role: 'user', content: prompt }];
            const max = req.game ? 64 : req.voice ? 128 : 256;
            const payload = gemini ? { systemInstruction: { parts: [{ text: system }] },
                contents: messages.slice(1).map(({ role, content }) => ({ role: role === 'assistant' ? 'model' : 'user', parts: [{ text: content }] })),
                generationConfig: { maxOutputTokens: 2048 } } :
                { model: spec.id, messages, stream: false, ...(ollama ? { think: false, options: { num_predict: max } } :
                    spec.type === 'openai' ? { max_completion_tokens: max * 8 } : { max_tokens: max }) };
            const data = await call(gemini ? `/models/${encodeURIComponent(spec.id)}:generateContent` :
                ollama ? '/api/chat' : '/chat/completions', { payload, signal: req.signal,
                timeout: req.voice ? deadline.voice : deadline.text });
            const parts = data?.candidates?.[0]?.content?.parts;
            const message = ollama ? data?.message : data?.choices?.[0]?.message;
            const generated = gemini ? (Array.isArray(parts) && parts.filter(part => !part?.thought && typeof part?.text === 'string')
                .map(part => part.text).join('')) : message?.content;
            const empty = req.broadcast ? 'EMPTY_ANSWER' : 'PROVIDER_RESPONSE';
            if (typeof generated !== 'string') throw fault((message && generated == null || gemini && Array.isArray(data?.candidates)) ? empty : 'PROVIDER_RESPONSE');
            // Compatible endpoints may embed the scratchpad in content instead of a separate field.
            const closedThought = [...generated.matchAll(/<\/think\s*>/gi)].at(-1);
            const visible = closedThought ? generated.slice(closedThought.index + closedThought[0].length) : generated;
            const raw = publicText(visible, req.voice ? 180 : 800);
            const text = dev ? shortUA(raw, req.voice ? 105 : 220) : raw;
            if (!text) throw fault(empty);
            return { text, generation_ms: Math.round(performance.now() - start) };
        },
    };
}
