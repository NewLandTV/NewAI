const events = new Set(['answer', 'voice_timing', 'voice_warm', 'bot_ready']);
const names = new Set(['first_ms', 'ms', 'stt_ms', 'llm_ms', 'tts_ms', 'total_ms']);

function diagnostic(event, metrics = {}) {
    if (process.env.NEWAI_LOG !== 'debug' || !events.has(event)) return;
    const safe = Object.fromEntries(Object.entries(metrics).filter(([key, value]) =>
        names.has(key) && Number.isInteger(value) && value >= 0 && value <= 3_600_000));
    process.stderr.write(`${JSON.stringify({ newai: event, ...safe })}\n`);
}

module.exports = { diagnostic };
