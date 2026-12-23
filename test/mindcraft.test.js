const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter, once } = require('node:events');
const { join } = require('node:path');
const { writeFile, rm } = require('node:fs/promises');
const { createRequire } = require('node:module');
const { spawn } = require('node:child_process');

test('game defers loading, frees idle weights but never evicts a shared model', async () => {
    const { core } = await import('../model/workbench-service.mjs');
    let loads = 0, closes = 0;
    const engine = core({ preset: 'fast', agents: [], broadcast_agent: 'ua', discord_agent: 'ua' }, {
        gameIdleMs: 15, load: async () => {
            loads++;
            return { close() { closes++; }, answer: async req => ({ text: req.game ? '게임' : '일반' }) };
        },
    });
    const game = { client: 'minecraft', prompt: '다음은?', history: [] };
    try {
        assert.equal((await engine.run('ready', game)).deferred, true);
        assert.equal(loads, 0);
        assert.equal(await engine.run('answer', game), '게임');
        await new Promise(resolve => setTimeout(resolve, 60));
        assert.equal(closes, 1);
        await engine.run('answer', game);
        await engine.run('ready', { client: 'discord' });
        await new Promise(resolve => setTimeout(resolve, 60));
        assert.equal(closes, 1);
        assert.equal(loads, 2);
    } finally { await engine.close(); }
});

test('UA uses live state for routine questions, not a cached reply or partial keyword match', async () => {
    const { play } = await import('../model/minecraft-play.mjs');
    const replies = [], calls = [];
    let time = 100000, scans = 0;
    const bot = Object.assign(new EventEmitter(), { health: 18, players: { Alex: {}, Sam: {} }, entity: {}, entities: {},
        chat: line => replies.push(line), pathfinder: { setMovements() {}, setGoal() {} }, clearControlStates() {} });
    const game = play(bot, { world: { getNearbyEntities() { scans++; return []; } }, mc: {}, pf: { Movements: class {} } }, {
        now: () => time, report() {}, name: '유아', persona: 'ua', ask: async (text, options) => {
            calls.push(options.history); return '생성한 답';
        } });
    for (const [sender, text] of [['Alex', '체력 얼마야?'], ['Alex', '체력 얼마야?'], ['Sam', '체력 관리 방법 알려줘']]) {
        bot.emit('chat', sender, '!ua ' + text);
        game.tick();
        await new Promise(setImmediate);
        time += 500; game.tick(); time += 6500;
        bot.health = 12;
    }
    assert.deepEqual(replies, ['지금 체력은 20 중 18입니다.', '지금 체력은 20 중 12입니다.', '생성한 답']);
    assert.deepEqual(calls, [[]]);
    assert.equal(scans, 3);
    game.stop();
});

test('game uses broadcast selection, ignores identity overrides and reuses loaded weights', async () => {
    const { core } = await import('../model/workbench-service.mjs');
    let loads = 0;
    const engine = core({ preset: 'fast', agents: [{ id: 'fox', name: '여우', instructions: '조용하게', preset: 'fast' }],
        broadcast_agent: 'fox', discord_agent: 'ua' }, { load: async () => {
        loads++;
        return { close() {}, answer: async request => ({ text: request.instructions }) };
    } });
    for (const client of ['broadcast', 'minecraft']) {
        assert.equal(await engine.run('answer', { client, agent: 'ua', prompt: '안녕', history: [] }), '여우. 조용하게');
    }
    assert.equal(loads, 1);
    await engine.close();
});

test('silent exploration, danger interruption, player chat, fairness and no late output after stop', async () => {
    const { play, choose, safeReply } = await import('../model/minecraft-play.mjs');
    const input = { quiet: 0, sincePlay: 0, audience: 'greet', message: { direct: false } };
    assert.equal(choose(input).kind, 'greet');
    input.message.direct = true;
    assert.equal(choose(input).kind, 'reply');
    assert.equal(choose({ ...input, sincePlay: 42 }).kind, 'explore');
    assert.equal(safeReply(' \n/op user'), '');
    const bot = new EventEmitter(), actions = [], output = [], requests = [];
    const position = { floored() { return this; }, offset() { return this; }, distanceTo() { return 2; }, x: 0, z: 0 };
    let now = 100000, danger = false, finish;
    class Goal {}
    Object.assign(bot, { entity: { position }, players: { Alex: {} }, health: 20, username: 'NewAI_UA',
        pathfinder: { setMovements() {}, setGoal() {} }, blockAt() {}, clearControlStates() {}, chat: text => output.push(text) });
    const session = play(bot, { world: { getNearbyEntities: () => danger ? [{ position }] : [] }, mc: { isHostile: () => true },
        pf: { Movements: class {}, goals: { GoalNear: Goal, GoalNearXZ: Goal, GoalInvert: Goal } } }, {
        ask: prompt => { requests.push(prompt); return new Promise(resolve => { finish = resolve; }); },
        report: (_, label, kind) => actions.push(kind), now: () => now, name: '유아' });
    session.tick();
    danger = true; now += 500; session.tick();
    bot.emit('chat', 'NewAI_UA', '유아 안녕');
    bot.emit('chat', 'Alex', '유아 뭐 해?');
    danger = false; now += 3000; session.tick();
    assert.deepEqual(actions, ['explore', 'flee', 'reply']);
    assert.equal(requests.length, 1);
    finish('탐험 중이에요.'); await new Promise(setImmediate);
    assert.deepEqual(output, ['탐험 중이에요.']);
    now += 8000; bot.emit('chat', 'Alex', '유아 어디야?'); session.tick();
    assert.equal(requests.length, 2);
    session.stop(); finish('늦은 답'); await new Promise(setImmediate);
    assert.equal(output.length, 1);
    assert.equal(bot.listenerCount('chat'), 0);
});

// Opt in with a dedicated cache folder. No game account, world files or external model.
test('pinned Mindcraft joins a local protocol fixture, explores, waves and disconnects', {
    skip: !process.env.NEWAI_TEST_MINDCRAFT, timeout: 360000,
}, async t => {
    const home = process.env.NEWAI_TEST_MINDCRAFT;
    const { install } = await import('../model/mindcraft-install.mjs');
    const { core, listener } = await import('../model/workbench-service.mjs');
    const root = await install(join(home, 'games'), () => {}, t.signal);
    assert.equal(await install(join(home, 'games'), assert.fail, t.signal), root);
    const load = createRequire(join(root, 'package.json'));
    const server = load('minecraft-protocol').createServer({ host: '127.0.0.1', version: '1.20.4', port: 0, 'online-mode': false });
    t.after(() => server.close());
    const data = load('minecraft-data')(server.version);
    let joined, view, waved = false, explored = false;
    server.on('connection', client => client.on('settings', packet => { view = packet.viewDistance; }));
    server.on('playerJoin', player => {
        joined = player.username;
        player.write('login', { ...data.loginPacket, entityId: player.id, gameMode: 0, isHardcore: false,
            previousGameMode: 1, hashedSeed: [0, 0], maxPlayers: 4, viewDistance: 8, reducedDebugInfo: false,
            enableRespawnScreen: true, isDebug: false, isFlat: true });
        player.write('position', { x: 0, y: 65, z: 0, yaw: 0, pitch: 0, flags: 0, teleportId: 1 });
        player.write('update_health', { health: 20, food: 20, foodSaturation: 5 });
        player.on('arm_animation', () => { waved = true; child.stdin.end(); });
    });
    const engine = core({ preset: 'fast', agents: [], broadcast_agent: 'ua' }, { load: async () => ({ close() {} }) });
    const key = 'a'.repeat(64), api = listener(engine, key), ticket = join(home, `test-${process.pid}.session`);
    await new Promise(resolve => api.listen(0, '127.0.0.1', resolve));
    t.after(async () => { api.close(); await engine.close(); await rm(ticket, { force: true }); });
    await writeFile(ticket, JSON.stringify({ port: api.address().port, key }));
    const child = spawn(process.execPath, ['model/mindcraft.mjs', String(server.socketServer.address().port), 'NewAI_UA', '유아'],
        { env: { ...process.env, NEWAI_SERVICE_TICKET: ticket }, stdio: ['pipe', 'pipe', 'inherit'], timeout: 18000 });
    t.after(() => child.kill());
    require('node:readline').createInterface({ input: child.stdout }).on('line', line => {
        if (line === 'NEWAI_PLAY explore') {
            explored = true;
            child.stdin.write('{"op":"audience","intent":"greet"}\n');
        }
    });
    assert.equal((await once(child, 'exit'))[0], 0);
    assert.equal(joined, 'NewAI_UA');
    assert.equal(view, 4);
    assert.ok(explored && waved);
});
