// Same local weights and synthetic prompts for CPU and CUDA; no fallback or broadcast output.
import { loadBuiltin } from '../model/workbench-service.mjs';

const [preset = 'quality', device = 'cpu', count = '3'] = process.argv.slice(2);
const repeats = Number(count);
if (!['fast', 'balanced', 'quality'].includes(preset) || !['cpu', 'cuda'].includes(device) ||
    !Number.isInteger(repeats) || repeats < 1 || repeats > 10) {
    console.error('node scripts/bench-model-device.mjs [fast|balanced|quality] [cpu|cuda] [1–10]');
    process.exit(2);
}

const fixtures = [
    ['viewer', '유아, 비가 오는 블록 세계에 집을 짓는다면 지붕을 어떤 모양으로 만들래요?'],
    ['host', '진행자 리허설이에요. 수학과 마인크래프트를 엮어서 시청자에게 낼 짧은 퀴즈 하나를 만들어 주세요.'],
    ['idle', '아무도 다녀가지 않은 블록 도서관 설계'],
];
let model;
try {
    const started = performance.now();
    model = await loadBuiltin(preset, device);
    console.log(JSON.stringify({ type: 'ready', preset, requested: device, device: model.device,
        gpu_layers: model.gpu_layers, load_ms: Math.round(performance.now() - started) }));
    await model.answer({ prompt: '연습용 인사 한 문장만 해 주세요.', agentPersona: 'dev' }, 25);
    for (let iteration = 0; iteration < repeats; iteration++) {
        for (const [index, [source, prompt]] of fixtures.entries()) {
            const result = await model.answer({ prompt, agentPersona: 'dev', source, broadcast: 'first' }, 42 + index);
            const elapsed = result.generation_ms - result.first_ms;
            const decode_tps = result.first_ms != null && result.output_tokens > 1 && elapsed > 0 ?
                Number(((result.output_tokens - 1) * 1000 / elapsed).toFixed(2)) : null;
            console.log(JSON.stringify({ type: 'fixture', iteration: iteration + 1, source, prompt, ...result, decode_tps }));
        }
    }
} catch (error) {
    console.error(JSON.stringify({ type: 'failed', preset, requested: device, code: error.code || 'MODEL_FAILURE' }));
    process.exitCode = 1;
} finally {
    await model?.close();
}
