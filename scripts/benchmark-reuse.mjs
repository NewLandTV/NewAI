// Three questions in a row through the built-in model: how long each answer takes and how much of the
// prompt was already in the context. Pass an older checkout (with node_modules linked in) to compare.
//   node scripts/benchmark-reuse.mjs [folder] [fast|balanced|quality]
import { createHash } from 'node:crypto';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { LlamaCompletion } from 'node-llama-cpp';

const root = path.resolve(process.argv[2] ?? '.');
const preset = process.argv[3] ?? 'fast';
const { openModel, modelPath } = await import(pathToFileURL(path.join(root, 'model/gguf-context.mjs')));
const calls = [];
const model = await openModel(modelPath(preset), {
    agentProfiles: true, device: 'cpu',
    completionFactory: options => {
        const completion = new LlamaCompletion(options);
        const generate = completion.generateCompletion.bind(completion);
        completion.generateCompletion = (tokens, settings) => {
            calls.push({ prompt_tokens: tokens.length, reused_tokens: options.contextSequence.nextTokenIndex });
            return generate(tokens, settings);
        };
        return completion;
    },
});
const questions = ['안녕하세요. 자기소개 해 주세요.', '마인크래프트에서 가로 8칸 세로 6칸 바닥은 몇 칸이에요?', '오늘 기분이 어때요?'];
try {
    for (const [index, prompt] of questions.entries()) {
        const started = performance.now();
        const answer = await model.answer({ prompt, history: [], agentPersona: 'dev', voice: false, instructions: '' }, 42 + index);
        console.log(JSON.stringify({ root: path.basename(root), preset, question: index + 1, seconds: +((performance.now() - started) / 1000).toFixed(2),
            first_text_s: answer.first_ms == null ? null : +(answer.first_ms / 1000).toFixed(2), ...calls[index],
            answer_sha256: createHash('sha256').update(answer.text).digest('hex').slice(0, 12) }));
    }
} finally { await model.close(); }
