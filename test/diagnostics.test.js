const assert = require('node:assert/strict');
const { test } = require('node:test');
const { spawnSync } = require('node:child_process');

test('debug is silent by default and diagnostic fields do not contain utterances or secrets', () => {
    const script = 'require("./diagnostics").diagnostic("answer", {ms: 15, first_ms: "secret", prompt: "private data"})';
    const quiet = spawnSync(process.execPath, ['-e', script], { env: { ...process.env, NEWAI_LOG: 'off' }, encoding: 'utf8' });
    const debug = spawnSync(process.execPath, ['-e', script], { env: { ...process.env, NEWAI_LOG: 'debug' }, encoding: 'utf8' });
    assert.equal(quiet.status, 0);
    assert.equal(quiet.stderr, '');
    assert.equal(debug.status, 0);
    assert.deepEqual(JSON.parse(debug.stderr), { newai: 'answer', ms: 15 });
});

test('the explicit OBS scene request receives a capability boundary instead of a generated claim', async () => {
    const { uaBoundary } = await import('../model/ua-persona.mjs');
    assert.match(uaBoundary('OBS 장면을 지금 게임 화면으로 직접 전환해 주세요.'), /직접 누를 수 없습니다/);
    assert.equal(uaBoundary('마인크래프트 집 입구에 뭘 놓으면 좋을까요?'), '');
});
