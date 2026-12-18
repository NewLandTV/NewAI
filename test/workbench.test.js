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

test('speech runs two syntheses at once and everything else alone in arrival order; recognition loads only for listeners', async () => {
    const { core, listener } = await import('../model/workbench-service.mjs');
    const gates = new Map();
    const log = [];
    const warms = [];
    let active = 0, peak = 0;
    const speechFactory = () => ({
        closed: false,
        close() {},
        warm: async listen => { warms.push(listen); },
        transcript: async () => { log.push('stt'); return '인식 결과'; },
        synth: text => new Promise(resolve => {
            active++;
            peak = Math.max(peak, active);
            log.push(`start:${text}`);
            gates.set(text, () => { active--; log.push(`end:${text}`); resolve(Buffer.from(text)); });
        }),
    });
    const engine = core({ preset: 'fast', discord_agent: 'ua', ai_agent: 'ua', broadcast_agent: 'ua', agents: [] }, { speechFactory });
    const key = 'a'.repeat(64);
    const server = listener(engine, key);
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const endpoint = `http://127.0.0.1:${server.address().port}`;
    const request = (op, input = {}, signal) => fetch(`${endpoint}/${op}`, { method: 'POST', signal,
        headers: { authorization: `Bearer ${key}` }, body: JSON.stringify({ client: 'broadcast', ...input }) })
        .then(async response => ({ status: response.status, ...(await response.json()) }));
    const until = async (condition, what) => {
        for (let wait = 0; wait < 400 && !condition(); wait++) await new Promise(resolve => setTimeout(resolve, 5));
        assert.ok(condition(), what);
    };
    const release = text => {
        const open = gates.get(text);
        gates.delete(text);
        open();
    };
    const settled = [];
    try {
        assert.deepEqual(await request('warm'), { status: 200, value: true });
        assert.deepEqual(await request('warm', { client: 'discord', listen: true }), { status: 200, value: true });
        await request('warm', { client: 'discord', listen: true });
        await request('warm');
        assert.deepEqual(warms, [false, true], 'recognition is requested once, and only by a client that listens');

        settled.push(request('tts', { text: 'a' }), request('tts', { text: 'b' }), request('tts', { text: 'c' }));
        await until(() => log.includes('start:a') && log.includes('start:b'), 'two syntheses start');
        await new Promise(resolve => setTimeout(resolve, 40));
        assert.equal(log.includes('start:c'), false, 'a third waits for a free place');
        assert.equal(peak, 2);
        release('a');
        await until(() => log.includes('start:c'), 'the waiting synthesis takes the freed place');
        assert.equal(peak, 2);

        const recognition = request('stt', { pcm: '' });
        const later = request('tts', { text: 'd' });
        settled.push(recognition, later);
        release('b');
        await new Promise(resolve => setTimeout(resolve, 40));
        assert.equal(log.includes('stt') || log.includes('start:d'), false, 'recognition waits for the running synthesis; a later one does not pass it');
        release('c');
        assert.equal((await recognition).value, '인식 결과');
        await until(() => log.includes('start:d'), 'the later synthesis runs after recognition');
        assert.ok(log.indexOf('stt') < log.indexOf('start:d'));
        release('d');
        assert.equal(Buffer.from((await later).value, 'base64').toString(), 'd');

        settled.push(request('tts', { text: 'e' }));
        await until(() => log.includes('start:e'), 'a synthesis is running');
        const abandoned = new AbortController();
        const dropped = request('stt', { pcm: '' }, abandoned.signal).catch(error => error.name);
        const behind = request('tts', { text: 'f' });
        settled.push(behind);
        await new Promise(resolve => setTimeout(resolve, 40));
        assert.equal(log.includes('start:f'), false);
        abandoned.abort();
        assert.equal(await dropped, 'AbortError');
        await until(() => log.includes('start:f'), 'giving up on the waiting job lets the one behind it start');
        assert.equal(active, 2);
        release('e');
        release('f');
        assert.equal(Buffer.from((await behind).value, 'base64').toString(), 'f');
        assert.equal(log.filter(entry => entry === 'stt').length, 1, 'the abandoned recognition never ran');
    } finally {
        // Open whatever is still held, also what starts only once another has finished.
        const drain = setInterval(() => { for (const text of [...gates.keys()]) release(text); }, 5);
        await Promise.allSettled(settled);
        clearInterval(drain);
        engine.close();
        await new Promise(resolve => server.close(resolve));
    }
});

test('one voice process answers numbered syntheses in any order and loads recognition on first use', async () => {
    const { LocalSpeech } = require('../local-model');
    const speech = new LocalSpeech({ script: '../test/fixtures/speech_double.py' });
    const decode = async pending => (await pending).toString();
    try {
        await speech.ready;
        const slow = speech.synth('slow');
        const fast = speech.synth('fast');
        assert.equal(await decode(fast), 'fast');
        assert.equal(await decode(slow), 'slow', 'each answer reaches the call that asked, though the later one finished first');

        const first = speech.synth('pair-1'), second = speech.synth('pair-2');
        await assert.rejects(speech.synth('pair-3'), { code: 'BUSY' });
        assert.deepEqual([await decode(first), await decode(second)], ['pair-1', 'pair-2'], 'both were inside the model together');

        const held = speech.synth('pair-held');
        await assert.rejects(speech.warm(), { code: 'BUSY' });
        assert.equal(await decode(speech.synth('pair-release')), 'pair-release');
        assert.equal(await decode(held), 'pair-held');

        assert.equal(await speech.transcript(Buffer.alloc(8)), 'loads=1');
        assert.equal(await speech.transcript(Buffer.alloc(8)), 'loads=1', 'recognition is loaded once');

        const abandoned = speech.synth('pair-abandoned');
        speech.close();
        await assert.rejects(abandoned);
        await assert.rejects(speech.synth('late'));
    } finally { speech.close(); }
});
