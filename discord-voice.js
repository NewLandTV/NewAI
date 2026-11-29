const { Readable } = require('node:stream');
const { performance } = require('node:perf_hooks');
const OpusScript = require('opusscript');
const { ChannelType } = require('discord.js');
const voice = require('@discordjs/voice');
const { diagnostic } = require('./diagnostics');
const { recognitionFailure } = require('./local-model');
const status = require('./discord-status.json');

const MAX_AUDIO = 48_000 * 4 * 12;
const SILENCE_MS = 650;
const IDLE_MS = 5 * 60_000;
const GREETING = '안녕하세요, 뉴 에이아이예요. 지금부터 대화할 수 있어요. 어떤 이야기부터 할까요?';
const UA_GREETING = '안녕하세요, 유아예요. 오늘은 뭐부터 같이 지어 볼까요?';

function speechText(input) {
    const text = input.replace(/https?:\/\/\S+/gi, '').replace(/<[@#][^>]+>/g, '').replace(/[`*_#~]/g, '')
        .replace(/\s+/g, ' ').trim();
    const chars = Array.from(text);
    if (chars.length <= 180) return text;
    const clipped = chars.slice(0, 180).join('');
    const lastSentence = [...clipped.matchAll(/[.!?。！？](?=\s|$)/gu)].at(-1);
    if (lastSentence && lastSentence.index > clipped.length / 2) return clipped.slice(0, lastSentence.index + 1);
    const lastWord = clipped.lastIndexOf(' ');
    return lastWord > clipped.length / 2 ? `${clipped.slice(0, lastWord)}…` : `${chars.slice(0, 179).join('')}…`;
}

function canRecord(session, speakerId) {
    return !session.closed && !session.busy && !session.capture && speakerId === session.owner;
}

function checkVoiceTools() {
    const opus = new OpusScript(48_000, 2, OpusScript.Application.VOIP);
    try {
        const pcm = Buffer.alloc(960 * 4);
        if (opus.decode(opus.encode(pcm, 960)).length !== pcm.length) throw new Error('Opus round trip');
    } finally { opus.delete(); }
}

function captureOpus(stream, onAudio) {
    const decoder = new OpusScript(48_000, 2, OpusScript.Application.VOIP);
    let buffers = [], size = 0, done = false;
    const finish = (deliver, failed = false) => {
        if (done) return;
        done = true;
        clearTimeout(timeout);
        decoder.delete();
        stream.destroy();
        const pcm = deliver && size >= 48_000 * 4 * .28 ? Buffer.concat(buffers, size) : null;
        buffers = [];
        onAudio(pcm, failed);
    };
    const timeout = setTimeout(() => finish(true), 12_000);
    stream.on('data', packet => {
        if (done) return;
        try {
            const chunk = decoder.decode(packet).subarray(0, MAX_AUDIO - size);
            size += chunk.length;
            buffers.push(chunk);
            if (size >= MAX_AUDIO) finish(true);
        } catch {
            finish(false, true);
        }
    });
    stream.once('end', () => finish(true));
    stream.once('close', () => finish(false));
    stream.once('error', () => finish(false, true));
    return () => finish(false);
}

class VoiceSessions {
    constructor({ speech, speechRuntime, model, conversations, transport = voice, report = () => {} }) {
        this.speechRuntime = speechRuntime || (() => ({ speech }));
        this.model = model;
        this.conversations = conversations;
        this.transport = transport;
        this.report = report;
        this.session = null;
    }

    say(code) {
        this.report(code);
        return status[code];
    }

    touch(session) {
        clearTimeout(session.idle);
        session.idle = setTimeout(() => this.close(session), IDLE_MS);
        session.idle.unref();
    }

    async join(message, greet) {
        if (this.session) return '이미 음성 대화가 진행 중이에요. 시작한 사람이 음성 종료를 보내면 다시 시작할 수 있어요.';
        const channel = message.member?.voice?.channel;
        if (channel?.type !== ChannelType.GuildVoice) return this.say('voice_channel');
        if (channel.viewable === false || !channel.speakable) return this.say('voice_permission');
        if (!channel.joinable) return this.say(channel.full ? 'voice_full' : 'voice_permission');
        const runtime = this.speechRuntime();
        if (!runtime.speech || runtime.speech.closed) return this.say(runtime.status || 'voice_warm_failed');
        this.report('voice_joining');
        const transport = this.transport;
        let connection, player;
        try {
            player = transport.createAudioPlayer();
            connection = transport.joinVoiceChannel({ guildId: message.guildId, channelId: channel.id,
                adapterCreator: message.guild.voiceAdapterCreator, selfMute: false, selfDeaf: false, daveEncryption: true });
        } catch {
            return this.say('voice_connect_failed');
        }
        const session = { owner: message.author.id, guild: message.guildId, channel: channel.id,
            key: Symbol('voice-session'), connection, player, speech: runtime.speech,
            closed: false, busy: true, capture: null, abort: new AbortController(), ready: false, failure: null };
        this.session = session;
        const fail = code => {
            if (session.closed) return;
            session.failure = code;
            if (session.ready) this.report(code);
            this.close(session);
        };
        const onNetworkClose = code => {
            // @discordjs/voice retries most codes before publishing its disconnected state.
            // Capture DAVE-required before the library drops the old networking instance.
            if (code === 4017) {
                session.daveRejected = true;
                queueMicrotask(() => fail('voice_dave_failed'));
            }
        };
        const onState = (_, current) => {
            if (current.networking !== session.networking) {
                session.networking?.off('close', onNetworkClose);
                session.networking = current.networking;
                session.networking?.prependOnceListener('close', onNetworkClose);
            }
            if ([transport.VoiceConnectionStatus.Destroyed, transport.VoiceConnectionStatus.Disconnected].includes(current.status)) {
                fail(session.daveRejected || current.closeCode === 4017 ? 'voice_dave_failed' :
                    session.ready ? 'voice_disconnected' : 'voice_connect_failed');
            }
        };
        session.unwatch = () => {
            connection.off('stateChange', onState);
            session.networking?.off('close', onNetworkClose);
        };
        connection.on('error', () => fail('voice_connect_failed'));
        connection.on('stateChange', onState);
        session.player.on('error', () => {
            session.playFailed = true;
            if (!session.closed) this.report('voice_play_failed');
        });
        try {
            onState(null, connection.state);
            if (session.closed) return this.say(session.failure);
            await transport.entersState(connection, transport.VoiceConnectionStatus.Ready,
                AbortSignal.any([session.abort.signal, AbortSignal.timeout(15_000)]));
            if (session.closed) return session.failure ? this.say(session.failure) : status.voice_disconnected;
            if (!connection.subscribe(session.player)) throw new Error('player subscription unavailable');
            session.onSpeaking = speaker => this.onSpeaking(session, speaker);
            connection.receiver.speaking.on('start', session.onSpeaking);
            session.ready = true;
            this.report('voice_connected');
            this.touch(session);
            if (greet) {
                this.speak(session, this.model.engine === 'ua' ? UA_GREETING : GREETING)
                    .catch(() => { if (!session.closed) this.report('voice_play_failed'); })
                    .finally(() => { session.busy = false; });
            } else {
                session.busy = false;
            }
            return '음성 대화를 시작했어요. 시작한 사람의 음성만 로컬에서 인식하고, 녹음은 저장하지 않아요. 답변은 채널에서 들리며 AI 음성이에요. 멘션 후 `음성 종료`로 나갈 수 있어요.';
        } catch {
            const cancelled = session.closed && !session.failure;
            this.close(session);
            return cancelled ? status.voice_disconnected : this.say(session.failure || 'voice_connect_failed');
        }
    }

    onSpeaking(session, userId) {
        if (!canRecord(session, userId)) return;
        this.touch(session);
        let stream;
        try {
            stream = session.connection.receiver.subscribe(userId, {
                end: { behavior: this.transport.EndBehaviorType.AfterSilence, duration: SILENCE_MS },
            });
            session.capture = captureOpus(stream, (pcm, failed) => {
                session.capture = null;
                if (session.closed) return;
                if (failed) return void this.report('voice_decode_failed');
                if (!pcm) return void this.report('voice_stt_empty');
                session.busy = true;
                this.reply(session, pcm).catch(() => { if (!session.closed) this.report('voice_play_failed'); })
                    .finally(() => { session.busy = false; });
            });
        } catch {
            stream?.destroy();
            this.report('voice_decode_failed');
        }
    }

    async reply(session, pcm) {
        const start = performance.now();
        let transcript;
        try {
            transcript = await session.speech.transcript(pcm);
        } catch (error) {
            if (!session.closed) this.report(recognitionFailure(error));
            return;
        }
        const sttMs = performance.now() - start;
        if (session.closed) return;
        if (!transcript) return void this.report('voice_stt_empty');
        let answer;
        try {
            answer = await this.conversations.ask(this.model, session.key, transcript, true);
        } catch (error) {
            if (error.code === 'BUSY') answer = '지금 다른 질문에 답하고 있어요. 잠시 후 다시 말해 주세요.';
            else if (error.code === 'TIMEOUT') {
                if (!session.closed) this.report('model_timeout');
                answer = '답변을 만드는 데 시간이 오래 걸렸어요. 한 가지씩 짧게 물어봐 주세요.';
            } else {
                if (!session.closed) this.report('model_generation_failed');
                answer = '지금은 답을 만들지 못했어요. 잠시 뒤 다시 말해 줄래요?';
            }
        }
        const llmMs = performance.now() - start - sttMs;
        if (session.closed) return;
        const ttsStarted = performance.now();
        await this.speak(session, answer || '질문을 듣긴 했지만 답을 만들지 못했어요. 짧게 다시 말해 줄래요?', () => {
            diagnostic('voice_timing', { stt_ms: Math.round(sttMs), llm_ms: Math.round(llmMs),
                tts_ms: Math.round(performance.now() - ttsStarted), total_ms: Math.round(performance.now() - start) });
        });
    }

    async speak(session, text, onPlay = () => {}) {
        const phrase = speechText(text);
        if (session.closed || !phrase) return;
        // Synthesize a short reply before playback: on slower CPUs a later chunk
        // would not arrive before the voice player runs out of Opus frames.
        let audio;
        try {
            audio = await session.speech.synth(phrase);
        } catch {
            if (!session.closed) this.report('voice_tts_failed');
            return;
        }
        if (session.closed) return;
        if (!audio.length) return void this.report('voice_tts_failed');
        const pcm = Readable.from([audio], { objectMode: false });
        const transport = this.transport;
        try {
            session.playFailed = false;
            const resource = transport.createAudioResource(pcm, { inputType: transport.StreamType.Raw });
            session.player.play(resource);
            await transport.entersState(session.player, transport.AudioPlayerStatus.Playing, AbortSignal.any([
                session.abort.signal, AbortSignal.timeout(5000),
            ]));
            if (session.closed) return;
            this.report('voice_playing');
            onPlay();
            await transport.entersState(session.player, transport.AudioPlayerStatus.Idle, AbortSignal.any([
                session.abort.signal, AbortSignal.timeout(45_000),
            ]));
            if (!session.closed && !session.playFailed) this.report('voice_listening');
        } finally {
            pcm.destroy();
            session.player.stop(true);
        }
    }

    leave(message) {
        const session = this.session;
        if (!session || session.guild !== message.guildId) return '이 서버에서 진행 중인 음성 대화가 없어요.';
        if (session.owner !== message.author.id) return '음성 대화를 시작한 사람이 종료할 수 있어요.';
        this.close(session);
        return '음성 대화를 종료했어요.';
    }

    onVoiceState(state, botId) {
        const session = this.session;
        if (session && state.guild.id === session.guild && state.channelId !== session.channel &&
            (state.id === session.owner || (state.id === botId && session.ready))) this.close(session);
    }

    close(session = this.session) {
        if (!session || session.closed) return;
        session.closed = true;
        session.abort.abort();
        clearTimeout(session.idle);
        session.unwatch?.();
        session.capture?.();
        if (session.onSpeaking) session.connection.receiver.speaking.off('start', session.onSpeaking);
        session.player.stop(true);
        if (session.connection.state.status !== this.transport.VoiceConnectionStatus.Destroyed) session.connection.destroy();
        this.conversations.clear(session.key);
        if (this.session === session) this.session = null;
        if (session.ready && !session.failure) this.report('voice_disconnected');
    }
}

module.exports = { VoiceSessions, speechText, canRecord, captureOpus, checkVoiceTools };
