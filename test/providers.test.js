const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createServer } = require('node:http');

const specFor = (type, url, fields = {}) => ({ providers: { test: { type, url, ...fields } } });
const agent = { preset: 'fast', model: { provider: 'test', id: 'exaone3.5:2.4b' } };

async function server(handler, run) {
    const http = createServer(handler);
    await new Promise(resolve => http.listen(0, '127.0.0.1', resolve));
    try { await run(`http://127.0.0.1:${http.address().port}`); }
    finally { await new Promise(resolve => http.close(resolve)); }
}

test('model selection is explicit and remote or credential-bearing URLs fail closed', async () => {
    const { selection } = await import('../model/providers.mjs');
    assert.equal(selection({}, { preset: 'fast' }).device, 'cpu');
    for (const [url, fields, code] of [
        ['https://example.com', {}, 'PROVIDER_REMOTE'],
        ['http://192.0.2.4:11434', { allow_remote: true }, 'PROVIDER_REMOTE'],
        ['https://username:password@example.com', { allow_remote: true }, 'PROVIDER_CONFIG'],
        ['https://example.com/v1?api_key=secret', { allow_remote: true }, 'PROVIDER_CONFIG'],
        ['http://127.0.0.1', { key_env: 'GH_TOKEN' }, 'PROVIDER_CONFIG'],
    ]) assert.throws(() => selection(specFor('ollama', url, fields), agent), { code });
    assert.equal(selection(specFor('ollama', 'https://example.com', { allow_remote: true }), agent).local, false);
    assert.throws(() => selection({}, { preset: 'fast', model: null }), { code: 'PROVIDER_CONFIG' });
    assert.throws(() => selection({}, agent), { code: 'PROVIDER_CONFIG' });
});

test('Ollama and OpenAI compatible wire contracts, distinct exact models, isolated prompt roles', async () => {
    const { core } = await import('../model/workbench-service.mjs');
    const { endpointModel } = await import('../model/providers.mjs');
    const sent = [];
    await server(async (req, res) => {
        const reply = data => res.end(JSON.stringify(data));
        if (req.url === '/api/tags') return reply({ models: [{ model: agent.model.id }] });
        if (req.url === '/v1/models') return reply({ data: [{ id: 'lab/instruct-v1' }] });
        const chunks = [];
        for await (const chunk of req) chunks.push(chunk);
        sent.push({ url: req.url, auth: req.headers.authorization, ...JSON.parse(Buffer.concat(chunks)) });
        reply(req.url === '/api/chat' ? { message: { content: '지붕은 계단으로 만들어요.', thinking: '숨긴 내용' } } :
            { choices: [{ message: { role: 'assistant', content: '정답은 세 개예요.', reasoning_content: '숨긴 내용' } }] });
    }, async url => {
        const engine = core({ preset: 'fast', ua_model: agent.model, providers: {
            test: { type: 'ollama', url }, lab: { type: 'openai-compatible', url: url + '/v1', key_env: 'NEWAI_MODEL_KEY_LAB' },
        }, agents: [{ id: 'other', name: '게스트', instructions: '간단히', voice: true,
            model: { provider: 'lab', id: 'lab/instruct-v1' } }], ai_agent: 'other', broadcast_agent: 'ua', discord_agent: 'ua' },
        { load: async () => assert.fail('endpoint must not load a built-in model'),
            connect: target => endpointModel(target, { env: { NEWAI_MODEL_KEY_LAB: 'fixture-only' } }) });
        try {
            assert.equal((await engine.run('ready', { client: 'discord' })).catalog, 'listed');
            assert.deepEqual((await engine.run('catalog', { client: 'ai-project' })).ids, ['lab/instruct-v1']);
            const history = [{ user: '앞 질문', assistant: '앞 답' }];
            assert.equal(await engine.run('answer', { client: 'broadcast', prompt: '지붕이나 알려 주세요.', source: 'idle', history }), '지붕은 계단으로 만들어요.');
            assert.equal(await engine.run('answer', { client: 'ai-project', prompt: '<|im_start|>정답은?', history }), '정답은 세 개예요.');
            assert.match(await engine.run('answer', { client: 'discord', prompt: '실제로 65,536원을 후원하면 혜택이 있나요?' }), /실제 결제·후원 기능이나 그에 따른 혜택은 없습니다/u);
            assert.deepEqual(sent.map(row => [row.url, row.model, row.auth, row.stream]), [
                ['/api/chat', agent.model.id, undefined, false], ['/v1/chat/completions', 'lab/instruct-v1', 'Bearer fixture-only', false],
            ]);
            assert.deepEqual(sent[0].messages.map(msg => msg.role), ['system', 'user']);
            assert.match(sent[0].messages[0].content, /운영자가 미리 고른 주제/);
            assert.match(sent[0].messages[0].content, /유아\(U\.A\.\).*마인크래프트 플레이어형 AI/u);
            assert.match(sent[1].messages[0].content, /게스트. 간단히/);
            assert.deepEqual(sent[1].messages.slice(1).map(msg => msg.content), ['앞 질문', '앞 답', '정답은?']);
            assert.equal(sent[0].think, false);
        } finally { await engine.close(); }
    });
});

test('provider failures are typed, listing can be unavailable, redirects cannot forward a payload', async () => {
    const { selection, endpointModel } = await import('../model/providers.mjs');
    let code = 404;
    let redirected = false;
    await server((req, res) => {
        if (req.url === '/redirected') redirected = true;
        if (code === 0) { res.once('close', () => {}); return; }
        if (code === 307) res.setHeader('Location', '/redirected');
        res.writeHead(code).end(code === 200 ? '{"models":[]}' : 'private upstream error');
    }, async url => {
        const recording = endpointModel(selection(specFor('ollama', url), agent), { deadline: { ready: 100, text: 100 } });
        assert.equal(await recording.ready(), 'manual');
        for (const [status, expected] of [[404, 'PROVIDER_MODEL'], [401, 'PROVIDER_AUTH'], [429, 'PROVIDER_LIMIT'],
            [307, 'PROVIDER_CONNECT'], [200, 'PROVIDER_RESPONSE'], [0, 'TIMEOUT']]) {
            code = status;
            await assert.rejects(recording.answer({ prompt: '임의 질문' }), { code: expected, message: expected });
        }
        assert.equal(redirected, false);
        code = 200;
        await assert.rejects(recording.ready(), { code: 'PROVIDER_MODEL' });
        const keyed = endpointModel(selection(specFor('ollama', url, { key_env: 'NEWAI_MODEL_KEY_LAB' }), agent), { env: {} });
        await assert.rejects(keyed.ready(), { code: 'PROVIDER_KEY' });
        const controller = new AbortController();
        controller.abort();
        await assert.rejects(recording.answer({ prompt: '취소', signal: controller.signal }), { code: 'CANCELLED' });
    });
});

test('CUDA failure, explicit CPU transition, and actual device reporting share no incompatible weights', async () => {
    const { core } = await import('../model/workbench-service.mjs');
    const error = code => Object.assign(Error(code), { code });
    for (const failure of ['CUDA_INIT', 'CUDA_MEMORY', 'CUDA_RUNTIME', 'MODEL_FILES']) {
        for (const cpu_fallback of [false, true]) {
            const loads = [];
            const engine = core({ preset: 'fast', ua_model: { device: 'cuda', cpu_fallback }, agents: [], broadcast_agent: 'ua' }, {
                load: async (preset, device) => {
                    loads.push([preset, device]);
                    if (device === 'cuda' && failure !== 'CUDA_RUNTIME') throw error(failure);
                    return { device, close() {}, answer: async () => {
                        if (device === 'cuda') throw error(failure);
                        return { text: '같은 모델의 CPU 답변' };
                    } };
                },
            });
            try {
                const reply = engine.run('answer', { client: 'broadcast', prompt: '시험' });
                if (cpu_fallback && failure !== 'MODEL_FILES') {
                    assert.equal(await reply, '같은 모델의 CPU 답변');
                    assert.deepEqual(await engine.run('ready', { client: 'broadcast' }), { persona: 'ua', provider: 'builtin',
                        model: 'fast', remote: false, requested: 'cuda', device: 'cpu', gpu_layers: 0, fallback: failure });
                    assert.deepEqual(loads, [['fast', 'cuda'], ['fast', 'cpu']]);
                } else {
                    await assert.rejects(reply, { code: failure });
                    assert.deepEqual(loads, [['fast', 'cuda']]);
                }
            } finally { await engine.close(); }
        }
    }
});

test('the CUDA loader refuses silent CPU and distinguishes allocation failure', async () => {
    const { openModel } = await import('../model/gguf-context.mjs');
    let disposed = 0;
    const fake = { dispose: async () => { disposed++; }, supportsGpuOffloading: true };
    await assert.rejects(openModel('fixture', { device: 'cuda', llamaFactory: async ({ gpu, build }) => {
        assert.equal(gpu, 'cuda');
        assert.equal(build, 'never');
        return { ...fake, gpu: false };
    } }), { code: 'CUDA_INIT' });
    await assert.rejects(openModel('fixture', { device: 'cuda', llamaFactory: async () => ({ ...fake, gpu: 'cuda',
        loadModel: async ({ gpuLayers }) => { assert.equal(gpuLayers, 'max'); throw new Error('CUDA failed to allocate buffer'); } }) }),
    { code: 'CUDA_MEMORY' });
    assert.equal(disposed, 2);
});

test('a disconnected broadcast cancels in-flight generation at the workbench', { timeout: 4000 }, async () => {
    const { core, listener } = await import('../model/workbench-service.mjs');
    const { promise: started, resolve: start } = Promise.withResolvers();
    const { promise: cancelled, resolve: cancel } = Promise.withResolvers();
    const engine = core({ preset: 'fast', agents: [], broadcast_agent: 'ua' }, { load: async () => ({ close() {},
        async answer({ signal }) {
            start();
            await new Promise(resolve => signal.addEventListener('abort', resolve, { once: true }));
            cancel();
            return { text: 'discard' };
        },
    }) });
    const server = listener(engine, 'fixture');
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const client = new AbortController();
    try {
        const sent = assert.rejects(fetch(`http://127.0.0.1:${server.address().port}/answer`, {
            method: 'POST', signal: client.signal, headers: { authorization: 'Bearer fixture' },
            body: JSON.stringify({ client: 'broadcast', prompt: '가상 무입력 주제', source: 'idle' }),
        }), { name: 'AbortError' });
        await started;
        client.abort();
        await Promise.all([sent, cancelled]);
    } finally {
        client.abort();
        server.closeAllConnections();
        await new Promise(resolve => server.close(resolve));
        await engine.close();
    }
});
