const { spawn } = require('node:child_process');
const { createInterface } = require('node:readline');
const path = require('node:path');
const { diagnostic } = require('./diagnostics');

const runtimeEnv = /^(PATH|SYSTEMROOT|WINDIR|HOME|USERPROFILE|APPDATA|LOCALAPPDATA|TMP|TEMP|LANG|LC_ALL|LD_LIBRARY_PATH|DYLD_LIBRARY_PATH|NEWAI_MODEL_ROOT|NEWAI_GGUF|NEWAI_THREADS|NEWAI_GPU|NEWAI_UA_PRESET|NEWAI_NATIVE|HF_HOME|HF_HUB_OFFLINE|TRANSFORMERS_OFFLINE|CUDA_VISIBLE_DEVICES|OMP_NUM_THREADS)$/i;
const fault = (code, message) => Object.assign(new Error(message), { code });
const wireErrors = {
    model_files: ['MODEL_FILES', '선택한 언어 모델 파일을 찾지 못했어요.'],
    model_start_failed: ['MODEL_START', '로컬 언어 모델을 열지 못했어요.'],
    generation_timed_out: ['TIMEOUT', '로컬 생성 시간이 초과됐어요.'],
    speech_files: ['VOICE_FILES', '음성 파일이 없거나 맞지 않아요.'],
    speech_tools: ['VOICE_TOOLS', '로컬 음성 도구를 불러오지 못했어요.'],
    speech_load: ['VOICE_WARM', '로컬 음성 모델을 열지 못했어요.'],
    speech_warm: ['VOICE_WARM', '로컬 음성 모델을 준비하지 못했어요.'],
    speech_stt_audio: ['VOICE_STT_AUDIO', '음성 인식에 전달된 형식이 맞지 않아요.'],
    speech_stt: ['VOICE_STT', '로컬 음성 인식에 실패했어요.'],
    speech_tts: ['VOICE_TTS', '로컬 음성 합성에 실패했어요.'],
};

function recognitionFailure(error) {
    if (error.code === 'VOICE_STT_AUDIO') return 'voice_stt_audio';
    if (error.code === 'TIMEOUT') return 'voice_stt_timeout';
    if (error.code === 'RUNTIME_EXIT') return 'voice_stt_interrupted';
    return 'voice_stt_failed';
}

class ModelProcess {
    constructor(script, args, { python = process.env.NEWAI_PYTHON || (process.platform === 'win32' ? 'python' : 'python3'),
        startupTimeout = 30_000, executable = python } = {}) {
        const modelEnv = Object.fromEntries(Object.entries(process.env).filter(([key]) => runtimeEnv.test(key)));
        this.child = spawn(executable, [path.join(__dirname, 'model', script), ...args],
            { env: modelEnv, stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true });
        this.numbered = new Map();
        this.lastId = 0;
        this.ready = this.waitFor('ready', startupTimeout);
        this.lines = createInterface({ input: this.child.stdout });
        this.lines.on('line', (line) => {
            try {
                const message = JSON.parse(line);
                const job = Number.isInteger(message.id) ? this.numbered.get(message.id) : this.pending;
                if (!job || message.type !== job.type) throw new Error('예상하지 못한 모델 응답이에요.');
                if (message.type === 'answer') diagnostic('answer', { ms: message.generation_ms, first_ms: message.first_ms });
                if (message.type === 'warmed') diagnostic('voice_warm', { ms: message.ms });
                const known = Object.hasOwn(wireErrors, message.error) && wireErrors[message.error];
                const error = message.error ? fault(...(known || ['MODEL_GENERATION', '로컬 모델이 응답을 만들지 못했어요.'])) : null;
                this.finish(error, message.text, job);
            } catch (error) {
                this.close(error);
            }
        });
        this.child.on('error', () => this.close(fault('RUNTIME_START', '로컬 실행 도구를 열지 못했어요.')));
        this.child.stdin.on('error', () => this.close());
        this.child.on('close', () => this.close(fault('RUNTIME_EXIT', '로컬 실행 도구가 종료됐어요.')));
    }

    waitFor(type, milliseconds) {
        return new Promise((resolve, reject) => {
            const timer = setTimeout(() => this.close(fault(type === 'ready' ? 'RUNTIME_START_TIMEOUT' : 'TIMEOUT',
                '로컬 응답 시간이 초과됐어요.')), milliseconds);
            this.pending = { type, resolve, reject, timer };
        });
    }

    finish(error, value, job = this.pending) {
        if (!job) return;
        if (job === this.pending) this.pending = null;
        else this.numbered.delete(job.id);
        clearTimeout(job.timer);
        if (error) job.reject(error);
        else job.resolve(value);
    }

    async request(message, type, timeout = 30_000) {
        await this.ready;
        if (this.closed) throw new Error('로컬 모델을 사용할 수 없어요.');
        if (this.pending || this.numbered.size) throw Object.assign(new Error('모델이 사용 중이에요.'), { code: 'BUSY' });
        const result = this.waitFor(type, timeout);
        this.child.stdin.write(`${JSON.stringify(message)}\n`);
        return result;
    }

    // Numbered requests may overlap; the runtime tags each reply with the same number.
    async requestNumbered(message, type, timeout, limit) {
        await this.ready;
        if (this.closed) throw new Error('로컬 모델을 사용할 수 없어요.');
        if (this.pending || this.numbered.size >= limit) throw Object.assign(new Error('모델이 사용 중이에요.'), { code: 'BUSY' });
        const id = ++this.lastId;
        const result = new Promise((resolve, reject) => {
            const timer = setTimeout(() => this.close(fault('TIMEOUT', '로컬 응답 시간이 초과됐어요.')), timeout);
            this.numbered.set(id, { id, type, resolve, reject, timer });
        });
        this.child.stdin.write(`${JSON.stringify({ ...message, id })}\n`);
        return result;
    }

    close(error = new Error('로컬 모델 연결을 닫았어요.')) {
        if (this.closed) return;
        this.closed = true;
        this.finish(error);
        for (const job of [...this.numbered.values()]) this.finish(error, undefined, job);
        this.lines.close();
        this.child.stdin.destroy();
        this.child.kill();
    }
}

class LocalModel extends ModelProcess {
    constructor({ python, engine = process.env.NEWAI_ENGINE || 'daily',
        checkpoint = process.env.NEWAI_CHECKPOINT || 'checkpoints/daily-final/model.json' } = {}) {
        if (!['daily', 'context', 'research', 'ua'].includes(engine)) {
            throw new Error('NEWAI_ENGINE은 daily, context, research, ua 중 하나로 지정해 주세요.');
        }
        if (engine === 'context' || engine === 'ua') {
            super('gguf-context.mjs', [engine === 'ua' ? 'serve-ua' : 'serve'],
                { executable: process.execPath, startupTimeout: 120_000 });
        } else if (engine === 'research') {
            const args = ['serve'];
            for (const [setting, option] of [['NEWAI_CONTEXT_BASE', '--base'], ['NEWAI_ADAPTER', '--adapter'],
                ['NEWAI_CONTEXT_DEVICE', '--device']]) {
                if (process.env[setting]) args.push(option, process.env[setting]);
            }
            super('context_model.py', args, { python, startupTimeout: 120_000 });
        } else {
            const script = path.extname(checkpoint).toLowerCase() === '.json' ? 'daily_model.py' : 'newai.py';
            super(script, ['serve', '--checkpoint', path.resolve(checkpoint)], { python });
        }
        this.engine = engine;
    }

    ask(prompt, { history = [], voice = false } = {}) {
        const timeout = ['context', 'ua'].includes(this.engine) ? (voice ? 55_000 : 130_000) :
            this.engine === 'research' ? 60_000 : 30_000;
        return this.request({ prompt, history, voice }, 'answer', timeout);
    }
}

// One voice process serves everyone: a single synthesis model, two overlapping syntheses, recognition loaded on first use.
const speechWorkers = 2;

class LocalSpeech extends ModelProcess {
    constructor({ python, script = 'speech_runtime.py' } = {}) {
        super(script, ['--threads', '1', '--workers', String(speechWorkers), '--listen-on-demand'],
            { python, startupTimeout: 90_000 });
    }

    async transcript(pcm) {
        if (!this.listening) await this.warm(true);
        return this.request({ operation: 'stt', pcm: pcm.toString('base64') }, 'speech');
    }

    async warm(listen = false) {
        const loading = listen === true && !this.listening;
        const result = await this.request({ operation: 'warm', ...(loading && { listen: true }) }, 'warmed', loading ? 120_000 : 75_000);
        if (loading) this.listening = true;
        return result;
    }

    async synth(text) {
        const pcm = await this.requestNumbered({ operation: 'tts', text }, 'speech', 75_000, speechWorkers);
        return Buffer.from(pcm, 'base64');
    }
}

module.exports = { LocalModel, LocalSpeech, recognitionFailure, speechWorkers };
