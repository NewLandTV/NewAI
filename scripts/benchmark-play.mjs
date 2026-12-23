// Run this script from each checkout (or pass a checkout directory), with --model for real CPU startup RSS.
import { EventEmitter } from 'node:events';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
const load = file => import(pathToFileURL(resolve(process.argv[2] || '.', 'model', file)));
if (process.argv.includes('--model')) {
    const { core } = await load('workbench-service.mjs');
    const engine = core({ preset: 'quality', agents: [], broadcast_agent: 'ua' }, { gameIdleMs: 500 });
    const rss = () => Math.round(process.memoryUsage.rss() / 1048576);
    const before = rss(), start = performance.now();
    try {
        await engine.run('ready', { client: 'minecraft' });
        console.log({ before, readyMiB: rss(), readyMs: Math.round(performance.now() - start) });
        if (process.argv.includes('--answer')) {
            const question = performance.now();
            const text = await engine.run('answer', { client: 'minecraft', history: [],
                prompt: '마인크래프트에서 체력 20/20, 낮, 주변 동물 cow, 떨어진 물건 없음. 직전 행동: 새로운 곳 탐험하기. 게임 채팅에 짧은 한국어 한 문장으로 답하세요. 상대의 말: 철은 어떻게 구해?' });
            console.log({ firstMs: Math.round(performance.now() - question), afterMiB: rss(), text });
            await new Promise(resolve => setTimeout(resolve, 2500));
            console.log({ afterIdleMiB: rss(), testIdleLimitMs: 500 });
        }
    } finally { await engine.close(); }
} else {
    const { play } = await load('minecraft-play.mjs');
    const position = { floored() { return this; }, offset() { return this; }, distanceTo() { return 6; }, x: 0, z: 0 };
    const bot = Object.assign(new EventEmitter(), { entity: { position }, players: { Alex: {} }, username: 'NewAI_UA',
        health: 20, time: { isDay: true }, async lookAt() {}, blockAt() {}, clearControlStates() {}, swingArm() {}, chat() { counts.replies++; },
        pathfinder: { setMovements() {}, setGoal() {} } });
    const counts = { calls: 0, replies: 0, scans: 0, fullLists: 0, exploration: 0 };
    const world = { getNearbyEntities() { counts.fullLists++; return Object.values(bot.entities); },
        getNearestBlocks() { counts.scans++; return [{ position, name: 'oak_log' }]; } };
    bot.entities = { 1: { name: 'cow', position } };
    class Goal {}
    let t = 1000000;
    const session = play(bot, { world, mc: { isHostile: () => false }, pf: { Movements: Goal,
        goals: { GoalNear: Goal, GoalNearXZ: Goal } } }, { name: '유아(U.A.)', persona: 'ua', now: () => t, random: () => .3,
        ask: async () => { counts.calls++; return '탐험'; }, report: (_, label, kind) => { if (kind === 'explore') counts.exploration++; } });
    const texts = ['안녕', '고마워', '체력 얼마야?', '지금 낮이야?', '인사해 줘', '철은 어떻게 구해?'];
    for (let i = 0; i < 600; i++, t += 500) {
        if (i % 20 === 0 && i / 20 < texts.length) bot.emit('chat', 'Alex', '!ua ' + texts[i / 20]);
        session.tick();
        await new Promise(setImmediate);
    }
    session.stop();
    console.log(counts);
}
