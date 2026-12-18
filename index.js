const { Client, Events, GatewayIntentBits } = require('discord.js');
const { LocalModel, LocalSpeech, recognitionFailure } = require('./local-model');
const { WorkbenchClient, workbenchModel } = require('./workbench-client');
const { Conversations } = require('./conversation');
const { diagnostic } = require('./diagnostics');
const messages = require('./discord-status.json');

function report(code) {
    if (Object.hasOwn(messages, code)) console.log(process.env.NEWAI_STUDIO === '1' ? `NEWAI_STATUS ${code}` : messages[code]);
}

function voiceFailure(error) {
    if (error.code === 'VOICE_FILES') return 'voice_files';
    if (['RUNTIME_START', 'VOICE_TOOLS'].includes(error.code)) return 'voice_tools';
    return 'voice_warm_failed';
}

function modelFailure(error, starting = false) {
    if (error.code === 'MODEL_FILES') return 'model_files';
    if (['TIMEOUT', 'RUNTIME_START_TIMEOUT'].includes(error.code)) return 'model_timeout';
    return starting ? 'model_start_failed' : 'model_generation_failed';
}

const loadModel = () => process.env.NEWAI_SERVICE_TICKET ? workbenchModel() : new LocalModel();

function voiceRuntime(notice, load = () => process.env.NEWAI_SERVICE_TICKET ? new WorkbenchClient() : new LocalSpeech()) {
    let speech, stage = 'voice_loading', stopped = false;
    return {
        current: () => stage === 'voice_ready' && speech && !speech.closed ? { speech } :
            { status: stage === 'voice_ready' ? 'voice_warm_failed' : stage },
        async prepare() {
            if (stopped) return null;
            try {
                notice('voice_loading');
                speech = load();
                await speech.warm(true);
                if (stopped) return null;
                notice(stage = 'voice_ready');
                return speech;
            } catch (error) {
                speech?.close();
                if (!stopped) notice(stage = voiceFailure(error));
                return null;
            }
        },
        close() { stopped = true; speech?.close(); },
    };
}

async function localCheck(kind) {
    if (kind === '--check-text') {
        let model;
        try {
            report('model_loading');
            model = loadModel();
            await model.ready;
        } catch (error) {
            model?.close();
            report(modelFailure(error, true));
            return false;
        }
        try {
            if (!(await model.ask('안녕하세요. 오늘은 어떤 이야기를 해 볼까요?'))?.trim()) throw new Error('empty reply');
            report('text_checked');
            return true;
        } catch (error) {
            report(modelFailure(error));
            return false;
        } finally { model.close(); }
    }
    return localVoiceCheck(report);
}

async function localVoiceCheck(notice, load) {
    const runtime = voiceRuntime(code => notice(code === 'voice_ready' ? 'voice_check_running' : code), load);
    try {
        try { require('./discord-voice').checkVoiceTools(); }
        catch { notice('voice_tools'); return false; }
        const speech = await runtime.prepare();
        if (!speech) return false;
        let sample;
        try {
            sample = await speech.synth('안녕하세요. 오늘도 반가워요.');
            if (!sample.length) throw new Error('empty synthesis');
        } catch { notice('voice_tts_failed'); return false; }
        try {
            if (!(await speech.transcript(sample))) { notice('voice_check_empty'); return false; }
        } catch (error) { notice(recognitionFailure(error)); return false; }
        notice('voice_checked');
        return true;
    } finally { runtime.close(); }
}

async function main() {
    const token = process.env.DISCORD_BOT_TOKEN?.trim();
    if (!token) { report('bot_token'); return false; }

    let model;
    report('model_loading');
    try {
        model = loadModel();
        await model.ready;
        report('model_ready');
    } catch (error) {
        model?.close();
        report(modelFailure(error, true));
        return false;
    }
    const conversations = new Conversations();
    const wantsVoice = process.env.NEWAI_VOICE === '1';
    const runtime = voiceRuntime(report);
    let audio;
    if (wantsVoice) {
        try {
            const { VoiceSessions, checkVoiceTools } = require('./discord-voice');
            checkVoiceTools();
            audio = new VoiceSessions({ speechRuntime: runtime.current, model, conversations, report });
        } catch { report('voice_tools'); }
    } else report('voice_off');
    const client = new Client({
        intents: [GatewayIntentBits.Guilds, GatewayIntentBits.GuildMessages,
            ...(audio ? [GatewayIntentBits.GuildVoiceStates] : [])],
        allowedMentions: { parse: [], repliedUser: false },
    });
    const close = () => { audio?.close(); conversations.close(); client.destroy(); model.close(); runtime.close(); };
    process.once('SIGINT', close);
    process.once('SIGTERM', close);

    client.once(Events.ClientReady, () => {
        diagnostic('bot_ready');
        report('bot_ready');
        if (audio) void runtime.prepare();
    });
    client.on(Events.Error, () => report('bot_connect'));
    if (audio) client.on(Events.VoiceStateUpdate, (_, state) => audio.onVoiceState(state, client.user?.id));
    client.on(Events.MessageCreate, async (message) => {
        if (message.author.bot || !message.inGuild() || !message.mentions.users.has(client.user.id)) return;
        const prompt = message.content.replace(new RegExp(`<@!?${client.user.id}>`, 'g'), '').trim();
        if (!prompt) return;

        const contextKey = `text:${message.guildId}:${message.channelId}:${message.author.id}`;
        let response;
        try {
            if (prompt === '대화 초기화') {
                conversations.clear(contextKey);
                response = '이 채널에서 저와 나눈 최근 대화 맥락을 지웠어요.';
            } else if (['음성 시작', '음성 시작 인사', '음성 종료'].includes(prompt)) {
                response = !audio ? messages[wantsVoice ? 'voice_tools' : 'voice_off'] : prompt === '음성 종료'
                    ? audio.leave(message) : await audio.join(message, prompt === '음성 시작 인사');
            } else {
                response = await conversations.ask(model, contextKey, prompt) ||
                    '답변을 만들지 못했어요. 가장 궁금한 한 가지를 짧게 말해 줄래요?';
            }
        } catch (error) {
            if (error.code !== 'BUSY') report(modelFailure(error));
            response = error.code === 'BUSY'
                ? '다른 질문에 답하고 있어요. 잠시 후 다시 시도해 주세요.'
                : error.code === 'TIMEOUT' ? '답변을 만드는 데 시간이 너무 오래 걸렸어요. 궁금한 점을 한 가지씩 물어봐 주세요.'
                    : '로컬 모델로 답변을 만들지 못했어요. 문제가 계속되면 관리자에게 알려 주세요.';
        }
        try {
            await message.reply(response);
        } catch {
            console.error('디스코드에서 답변을 전송하지 못했어요.');
        }
    });

    try {
        await client.login(token);
        return true;
    } catch (error) {
        close();
        report(error.code === 'TokenInvalid' ? 'bot_token' : 'bot_connect');
        return false;
    }
}

if (require.main === module) {
    const check = process.argv[2];
    (['--check-text', '--check-voice'].includes(check) ? localCheck(check) : main())
        .then(ok => { if (!ok) process.exitCode = 1; })
        .catch(() => { report('bot_connect'); process.exitCode = 1; });
}

module.exports = { voiceRuntime, modelFailure, localVoiceCheck };
