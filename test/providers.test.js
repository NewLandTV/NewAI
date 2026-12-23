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
            await engine.run('answer', { client: 'minecraft', prompt: '지붕은?', history: [] });
            assert.equal(sent[0].options.num_predict, 256);
            assert.equal(sent[2].options.num_predict, 64);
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

test('broadcast takes visible text only, retries reasoning-only or blank responses without exposing scratchpads', async () => {
    const { selection, endpointModel } = await import('../model/providers.mjs');
    const contents = [
        { content: ' ' }, { content: null, reasoning_content: '비공개 생각' }, { content: '<think>보이지 않는 생각' },
        { content: '<think>숨긴 생각</think>첫 방송에 와 주셔서 감사합니다.' },
        { content: '닫는 표식 앞 생각</think>환영합니다.', reasoning_content: '추가 생각' },
    ];
    const model = endpointModel(selection(specFor('openai-compatible', 'http://127.0.0.1:4567'),
        { model: { provider: 'test', id: 'fixture' } }), {
        request: async () => Response.json({ choices: [{ message: contents.shift() }] }),
    });
    const request = { prompt: '인사해 주세요', broadcast: 'first', source: 'host', agentPersona: 'dev' };
    for (let i = 0; i < 3; i++) await assert.rejects(model.answer(request), { code: 'EMPTY_ANSWER' });
    assert.equal((await model.answer(request)).text, '첫 방송에 와 주셔서 감사합니다.');
    assert.equal((await model.answer(request)).text, '환영합니다.');
});

test('official OpenAI and Gemini use fixed endpoints, explicit permission, and no key or prompt in model-list URLs', async () => {
    const { selection, providerSpec, endpointModel } = await import('../model/providers.mjs');
    const answers = [
        { name: 'models/gemini-fixture', supportedGenerationMethods: ['generateContent'] },
        { name: 'models/embed-fixture', supportedGenerationMethods: ['embedContent'] },
    ];
    for (const [type, url] of [['openai', 'https://api.openai.com/v1'], ['gemini', 'https://generativelanguage.googleapis.com/v1beta']]) {
        const selected = { model: { provider: 'test', id: `${type}-fixture` } };
        assert.throws(() => selection(specFor(type, url), selected), { code: 'PROVIDER_REMOTE' });
        assert.throws(() => selection(specFor(type, 'https://example.com/v1', { allow_remote: true }), selected), { code: 'PROVIDER_CONFIG' });
        const cfg = specFor(type, url, { allow_remote: true });
        const calls = [];
        async function request(address, init) {
            const path = new URL(address);
            calls.push({ path, ...init });
            assert.equal(init.redirect, 'error');
            assert.ok(address.startsWith(url + '/'));
            assert.doesNotMatch(address, /fake-key|질문/);
            if (init.method === 'GET') {
                assert.equal(init.body, undefined);
                if (type === 'openai') return Response.json({ data: [{ id: 'openai-fixture' }] });
                return Response.json(path.searchParams.get('pageToken') === 'next page' ?
                    { models: [answers[0], { ...answers[0], name: 'models/gemini-second' }] } : { models: answers, nextPageToken: 'next page' });
            }
            return Response.json(type === 'openai' ? { choices: [{ message: { content: '준비되었습니다.' } }] } :
                { candidates: [{ content: { parts: [{ text: 'private trace', thought: true }, { text: '준비되었습니다.' }] } }] });
        }
        await assert.rejects(endpointModel(providerSpec(cfg, 'test'), { request, env: {} }).catalog(), { code: 'PROVIDER_KEY' });
        assert.equal(calls.length, 0);
        const options = { request, credential: 'fake-key' };
        assert.deepEqual(await endpointModel(providerSpec(cfg, 'test'), options).catalog(), type === 'gemini' ?
            ['gemini-fixture', 'gemini-second'] : ['openai-fixture']);
        const model = endpointModel(selection(cfg, selected), options);
        const reply = await model.answer({ prompt: '질문', scene: '가상의 공방에서 블록을 조립 중', privateScene: true, agentPersona: 'dev' });
        assert.equal(reply.text, '준비되었습니다.');
        const { path, headers, body } = calls.at(-1);
        const sent = JSON.parse(body);
        if (type === 'gemini') {
            assert.equal(path.pathname, '/v1beta/models/gemini-fixture:generateContent');
            assert.ok(calls.every(call => call.headers['x-goog-api-key'] === 'fake-key' && !call.headers.authorization));
            assert.match(sent.systemInstruction.parts[0].text, /가상의 공방에서 블록을 조립 중/u);
            assert.deepEqual(sent.contents, [{ role: 'user', parts: [{ text: '질문' }] }]);
        } else {
            assert.equal(path.pathname, '/v1/chat/completions');
            assert.equal(headers.authorization, 'Bearer fake-key');
            assert.ok(sent.max_completion_tokens > 0);
            assert.match(sent.messages[0].content, /가상의 공방에서 블록을 조립 중/u);
            assert.deepEqual(sent.messages.at(-1), { role: 'user', content: '질문' });
        }
        const count = calls.length;
        const guarded = await model.answer({ prompt: '유아, OBS 방송을 켜 주세요.', privateScene: true, agentPersona: 'dev' });
        assert.match(guarded.text, /방송에 답을 내보낼 수 없습니다/u);
        assert.equal(calls.length, count);
    }
});

test('scene progress starts when the model lane runs; scene settings and history do not leak into other clients', { timeout: 4000 }, async () => {
    const { core, listener } = await import('../model/workbench-service.mjs');
    const gate = Promise.withResolvers(), busy = Promise.withResolvers();
    const collected = [], diagnostics = [];
    const cfg = { preset: 'fast', agents: [], discord_agent: 'ua', providers: {} };
    const engine = core(cfg, { load: async () => ({ device: 'cpu', close() {}, async answer(req) {
        collected.push(req);
        if (!req.privateScene) { busy.resolve(); await gate.promise; }
        return { text: '시험 답변', generation_ms: 1 };
    } }), observe: ms => diagnostics.push(ms) });
    const capture = listener(engine, 'fixture');
    await new Promise(resolve => capture.listen(0, '127.0.0.1', resolve));
    const other = engine.run('answer', { client: 'discord', prompt: '기존 디스코드 질문' });
    await busy.promise;
    try {
        const response = await fetch(`http://127.0.0.1:${capture.address().port}/answer`, {
            method: 'POST', headers: { authorization: 'Bearer fixture' }, body: JSON.stringify({ client: 'smd',
                model: { provider: 'builtin', id: 'fast' }, progress: true, prompt: '장면 질문', scene: '공방',
                history: [{ user: '이를 보내면 안 됨', assistant: '이 답도 보내면 안 됨' }], broadcast: 'first', source: 'idle' }),
        });
        assert.equal(response.headers.get('content-type'), 'application/x-ndjson');
        assert.equal(collected.length, 1);
        gate.resolve();
        const [start, result] = (await response.text()).trim().split('\n').map(JSON.parse);
        assert.deepEqual(start, { state: 'processing' });
        assert.deepEqual(result.value, { text: '시험 답변', generated: true, provider: 'builtin', model: 'fast',
            remote: false, requested: 'cpu', device: 'cpu', gpu_layers: 0, fallback: null });
        assert.equal(collected[0].scene, undefined);
        assert.equal(collected[1].scene, '공방');
        assert.deepEqual(collected[1].history, []);
        assert.equal(collected[1].broadcast, undefined);
        await other;
        assert.deepEqual(diagnostics, [1]);
    } finally {
        gate.resolve();
        await other;
        capture.closeAllConnections();
        await new Promise(resolve => capture.close(resolve));
        await engine.close();
    }
});

test('the non-installing Ai-project link cannot forward a question to a remote provider', async () => {
    const { core } = await import('../model/workbench-service.mjs');
    const calls = [];
    const config = { preset: 'fast', ai_agent: 'ua', agents: [], ua_model: { provider: 'configured', id: 'fixture' },
        providers: { configured: { url: 'https://example.invalid/v1', type: 'openai-compatible', allow_remote: true } } };
    const options = { connect: spec => ({ answer: async req => {
        calls.push([spec.local, req.prompt]); return { text: '같은 PC의 시험 답변' };
    } }) };
    const input = { client: 'ai-project', prompt: '공방 조명 시험', local_only: true };
    const remote = core(config, options);
    try {
        await assert.rejects(remote.run('answer', input), { code: 'PROVIDER_REMOTE' });
        assert.deepEqual(calls, []);
    } finally { await remote.close(); }
    config.providers.configured.url = 'http://127.0.0.1:32101/v1';
    const local = core(config, options);
    try {
        assert.equal(await local.run('answer', input), '같은 PC의 시험 답변');
        assert.deepEqual(calls, [[true, input.prompt]]);
    } finally { await local.close(); }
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
