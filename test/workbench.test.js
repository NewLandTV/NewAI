const { test } = require('node:test');
const assert = require('node:assert/strict');
const { mkdtemp, writeFile, rm } = require('node:fs/promises');
const { tmpdir } = require('node:os');
const { join } = require('node:path');
const { WorkbenchClient } = require('../workbench-client');
const { Conversations } = require('../conversation');

test('two clients share weights, not turn histories or agent settings; speech is reused separately', async () => {
    const { core, listener } = await import('../model/workbench-service.mjs');
    let loads = 0, warms = 0;
    const engine = core({ preset: 'fast', discord_agent: 'ua', ai_agent: 'other', broadcast_agent: 'ua', agents: [
        { id: 'other', name: '방송 편집자', instructions: '정확하게', preset: 'fast', voice: false },
    ] }, { load: async () => {
        loads++;
        return { close() {}, answer: async req => ({ text: JSON.stringify(req) }) };
    }, speechFactory: () => ({ warm: async () => { warms++; }, synth: async () => Buffer.from([1, 2, 3]), close() {} }) });
    const key = 'a'.repeat(64);
    const server = listener(engine, key);
    const folder = await mkdtemp(join(tmpdir(), 'newai-workbench-'));
    const ticket = join(folder, 'session');
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const port = server.address().port;
    const endpoint = `http://127.0.0.1:${port}`;
    async function request(op, input, auth = key) {
        const response = await fetch(`${endpoint}/${op}`, { method: 'POST', headers: { authorization: `Bearer ${auth}` },
            body: JSON.stringify(input) });
        return { status: response.status, ...(await response.json()) };
    }
    const memory = new Conversations();
    try {
        await writeFile(ticket, JSON.stringify({ port, key }));
        const discord = new WorkbenchClient(ticket);
        discord.engine = 'ua';
        assert.equal((await request('ready', { client: 'discord' }, 'wrong')).status, 401);
        await discord.request('ready');
        await memory.ask(discord, 'channel:user1', '첫 비공개 질문');
        const [ai, dialog, other] = await Promise.all([
            request('answer', { client: 'ai-project', prompt: '편집해 줘', history: [], agent: 'ua', voice: true }),
            memory.ask(discord, 'channel:user1', '이어지는 질문'),
            memory.ask(discord, 'channel:user2', '다른 사람'),
        ]);
        assert.deepEqual(JSON.parse(dialog).history.map(row => row.user), ['첫 비공개 질문']);
        assert.deepEqual(JSON.parse(other).history, []);
        const aiPrompt = JSON.parse(ai.value);
        assert.deepEqual(aiPrompt.history, []);
        assert.equal(aiPrompt.agentPersona, false);
        assert.equal(aiPrompt.voice, false);
        assert.match(aiPrompt.instructions, /방송 편집자/);
        assert.equal(loads, 1);
        assert.equal((await request('warm', { client: 'ai-project' })).error, 'VOICE_TOOLS');
        await Promise.all([discord.warm(), request('warm', { client: 'broadcast' })]);
        assert.equal(warms, 1);
        assert.deepEqual(await discord.synth('시험'), Buffer.from([1, 2, 3]));
        await writeFile(ticket, JSON.stringify({ port, key: 'b'.repeat(64) }));
        await assert.rejects(discord.ask('이전 맥락을 보내지 않아요'), { code: 'RUNTIME_EXIT' });
    } finally {
        memory.close();
        engine.close();
        await new Promise(resolve => server.close(resolve));
        await rm(folder, { recursive: true });
    }
});

test('warm readiness bypasses a busy model; queued cancellation frees a slot immediately', { timeout: 3000 }, async () => {
    const { core } = await import('../model/workbench-service.mjs');
    const gate = Promise.withResolvers(), active = Promise.withResolvers();
    const stages = [], calls = [];
    let loads = 0;
    const engine = core({ preset: 'fast', agents: [], discord_agent: 'ua', broadcast_agent: 'ua', ai_agent: 'ua' }, {
        broadcastWait: 25,
        load: async () => {
            loads++;
            return { close() {}, async answer(req) {
                calls.push(req);
                if (req.prompt === '긴 답') { active.resolve(); await gate.promise; }
                return { text: '답변' };
            } };
        },
    });
    const long = engine.run('answer', { client: 'discord', prompt: '긴 답' });
    try {
        await active.promise;
        assert.equal((await engine.run('ready', { client: 'broadcast' })).model, 'fast');
        const expired = assert.rejects(engine.run('answer', { client: 'broadcast', prompt: '오래 대기한 질문',
            onProgress: stage => stages.push(stage) }), { code: 'BUSY' });
        const cancel = new AbortController();
        const rejected = assert.rejects(engine.run('answer', { client: 'broadcast', prompt: '취소한 질문', signal: cancel.signal }),
            { code: 'CANCELLED' });
        const next = engine.run('answer', { client: 'preview', agent: 'ua', prompt: '대화·행동 질문' });
        await assert.rejects(engine.run('answer', { client: 'ai-project', prompt: '자리 없음' }), { code: 'BUSY' });
        cancel.abort();
        await rejected;
        const last = engine.run('answer', { client: 'ai-project', prompt: '새 요청' });
        await expired;
        assert.deepEqual(stages, ['queued']);
        assert.equal(calls.length, 1);
        gate.resolve();
        await Promise.all([next, last, long]);
        assert.deepEqual(calls.map(call => call.prompt), ['긴 답', '대화·행동 질문', '새 요청']);
        assert.equal(loads, 1);
    } finally { gate.resolve(); await long; await engine.close(); }
});
