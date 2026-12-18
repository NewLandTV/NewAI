const { readFile } = require('node:fs/promises');

class WorkbenchClient {
    constructor(ticket = process.env.NEWAI_SERVICE_TICKET) { this.ticket = ticket; }

    async request(op, options = {}) {
        try {
            const { port, key } = JSON.parse(await readFile(this.ticket, 'utf8'));
            if (!Number.isInteger(port) || port < 1 || port > 65535 || !/^[a-f0-9]{64}$/.test(key)) throw Error();
            if (this.sessionKey && this.sessionKey !== key) throw Error();
            this.sessionKey = key;
            const response = await fetch(`http://127.0.0.1:${port}/${op}`, {
                method: 'POST', redirect: 'error', signal: AbortSignal.timeout(270_000),
                headers: { authorization: `Bearer ${key}`, 'content-type': 'application/json' },
                body: JSON.stringify({ ...options, client: 'discord' }),
            });
            const body = await response.json();
            if (!response.ok) throw Object.assign(Error('로컬 처리 오류'), { code: body.error });
            return body.value;
        } catch (error) {
            throw Object.assign(Error('로컬 작업대 연결을 확인해 주세요.'), {
                code: error.name === 'TimeoutError' ? 'TIMEOUT' : error.code || 'RUNTIME_EXIT',
            });
        }
    }

    ask(prompt, options) { return this.request('answer', { prompt, ...options }); }
    warm(listen = false) { return this.request('warm', listen === true ? { listen: true } : {}); }
    transcript(pcm) { return this.request('stt', { pcm: pcm.toString('base64') }); }
    async synth(text) { return Buffer.from(await this.request('tts', { text }), 'base64'); }
    close() { this.closed = true; }
}

function workbenchModel() {
    const model = new WorkbenchClient();
    model.ready = model.request('ready').then(({ persona }) => { model.engine = persona; });
    return model;
}

module.exports = { WorkbenchClient, workbenchModel };
