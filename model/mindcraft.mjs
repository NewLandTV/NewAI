import { createInterface } from 'node:readline';
import { dirname, join } from 'node:path';
import { WorkbenchClient } from '../workbench-client.js';
import { install, modules } from './mindcraft-install.mjs';
import { play } from './minecraft-play.mjs';

const [portText, username, name] = process.argv.slice(2);
const port = Number(portText);
const controller = new AbortController();
const client = new WorkbenchClient(process.env.NEWAI_SERVICE_TICKET, 'minecraft');
const messages = {
    ready: '방송 에이전트의 모델을 확인하고 있어요.',
    download: 'Mindcraft 원본을 내려받고 확인하고 있어요.',
    install: '처음 한 번만 게임 실행 도구를 설치하고 있어요.',
    connect: `LAN 월드에 접속하고 있어요 · ${username} · ${port}`,
    model: '모델 응답을 받지 못했어요. 주변을 살피며 다음 요청을 기다려요.',
};
const errors = {
    ready: '공통 처리와 방송 에이전트의 모델 설정을 확인해 주세요.',
    download: 'Mindcraft를 준비하지 못했어요. 인터넷 연결과 tar 설치를 확인해 주세요.',
    install: '게임 도구 설치 실패 · Node.js와 npm, 인터넷 연결을 확인해 주세요.',
    connect: 'LAN 월드에 연결하지 못했어요. 포트, 게임 버전과 닉네임 중복을 확인해 주세요.',
    action: '게임 연결이 끊어졌어요. 월드를 확인하고 다시 켜 주세요.',
};
let bot, game, timer, timeout, phase = 'ready';
function report(key, action, kind) {
    if (key !== 'model') phase = key;
    if (kind) console.log('NEWAI_PLAY ' + kind);
    console.log('NEWAI_GAME ' + (messages[key] || `${name} (${username}) · ${action}`));
}
function stop(failed = false) {
    if (controller.signal.aborted) return;
    controller.abort();
    clearInterval(timer);
    clearTimeout(timeout);
    if (failed) console.log('NEWAI_GAME ' + errors[phase]);
    try { game?.stop(); bot?.quit(); } finally { setTimeout(() => process.exit(failed ? 2 : 0), 200); }
}
const input = createInterface({ input: process.stdin });
input.on('close', () => stop());
input.on('line', line => {
    let event;
    try { event = JSON.parse(line); } catch { return; }
    if (event.op === 'stop') stop();
    else if (event.op === 'audience') game?.audienceCue(event.intent);
});
try {
    report('ready');
    if (!Number.isInteger(port) || port < 1 || port > 65535 || !/^\w{3,16}$/.test(username)) throw Error();
    const { persona } = await client.request('ready');
    controller.signal.throwIfAborted();
    const home = join(dirname(client.ticket), 'games');
    const root = await install(home, report, controller.signal);
    phase = 'install';
    const api = await modules(root, port);
    controller.signal.throwIfAborted();
    report('connect');
    bot = api.mc.initBot(username);
    timeout = setTimeout(() => stop(true), 45000);
    for (const event of ['error', 'kicked', 'end']) bot.on(event, () => stop(true));
    bot.once('spawn', () => {
        clearTimeout(timeout);
        if (controller.signal.aborted) return;
        game = play(bot, api, { ask: client.ask.bind(client), name, persona, report });
        timer = setInterval(() => game.tick(), 500);
    });
} catch { stop(true); }
