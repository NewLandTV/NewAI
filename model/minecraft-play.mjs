// One choice per turn. Age grows the need to resume play, even during a busy chat.
export function choose({ danger, player, animal, item, audience, message, quiet, sincePlay, planned }) {
    const options = [{ kind: 'explore', score: (planned === 'explore' ? 35 : 19) + Math.min(48, quiet * 1.6) + Math.min(80, sincePlay * 2) }];
    if (danger) options.push({ kind: 'flee', score: 200, target: danger });
    if (player) options.push({ kind: 'greet', score: 59, target: player });
    if (animal) options.push({ kind: 'observe', score: planned === 'observe' ? 93 : 35, target: animal });
    if (item) options.push({ kind: 'collect', score: planned === 'collect' ? 93 : 55, target: item });
    if (audience) options.push({ kind: audience, score: audience === 'attention' ? 45 : 76, audience: true });
    if (message) options.push({ kind: 'reply', score: message.direct ? 94 : 51, target: message });
    return options.sort((a, b) => b.score - a.score)[0];
}

export function safeReply(text) {
    if (typeof text !== 'string') return '';
    const line = text.replace(/[\p{Cc}\p{Cf}§]/gu, ' ').trim();
    return /^[!/.]|https?:|<\||@everyone|@here/iu.test(line) ? '' : Array.from(line).slice(0, 94).join('');
}

const labels = { flee: '위험에서 벗어나기', explore: '새로운 곳 탐험하기', greet: '인사하기',
    reply: '게임 대화에 답하기', attention: '방송 질문 듣기', observe: '동물 관찰하기', collect: '떨어진 물건 줍기' };

export function play(bot, { mc, world, pf }, { ask, report, name, now = Date.now, random = Math.random }) {
    const moves = new pf.Movements(bot);
    Object.assign(moves, { canDig: false, allow1by1towers: false, allowParkour: false, scafoldingBlocks: [] });
    bot.pathfinder.setMovements(moves);
    let lastPlay = now(), interaction = now(), next = 0, lastPlan = 0, lastReply = 0, lastGreet = 0;
    let audience, message, planned, planRequest, landmark, active = '', busy = false, closed = false, turn = 0;
    let lastSender = '', history = [], repliedAt = 0;
    const distance = entity => entity.position.distanceTo(bot.entity.position);
    const face = entity => bot.lookAt(entity.position.offset(0, entity.height || 1, 0), false).catch(() => {});
    const near = (pos, radius) => new pf.goals.GoalNear(pos.x, pos.y, pos.z, radius);
    function explore() {
        if (landmark) {
            const goal = landmark;
            landmark = null;
            if (distance(goal) < 28 && distance(goal) > 3) {
                bot.pathfinder.setGoal(near(goal.position, 3));
                return;
            }
        }
        const angle = (turn++ * 2.4) + random();
        const origin = bot.entity.position.floored();
        // Find walkable ground rather than aiming at mid-air on hills.
        for (let r = 13; r >= 4; r -= 3) {
            for (const dy of [0, 1, -1, 2, -2, 3, -3]) {
                const p = origin.offset(Math.round(Math.cos(angle) * r), dy, Math.round(Math.sin(angle) * r));
                if (bot.blockAt(p.offset(0, -1, 0))?.boundingBox === 'block' &&
                    bot.blockAt(p)?.name === 'air' && bot.blockAt(p.offset(0, 1, 0))?.name === 'air') {
                    bot.pathfinder.setGoal(near(p, 1));
                    return;
                }
            }
        }
        bot.pathfinder.setGoal(new pf.goals.GoalNearXZ(origin.x + Math.round(Math.cos(angle) * 7),
            origin.z + Math.round(Math.sin(angle) * 7), 2));
    }
    function chat(sender, raw) {
        if (closed || sender === bot.username || !raw?.trim()) return;
        const addressed = /^!ua\s+/i.test(raw.trim());
        const text = raw.trim().replace(/^!ua\s+/i, '').slice(0, 150);
        if (!text || /^[!/]/.test(text)) return;
        const direct = addressed || [name, bot.username, ...(name.includes('유아') ? ['유아'] : [])]
            .some(alias => alias && text.toLowerCase().includes(alias.toLowerCase()));
        const followup = sender === lastSender && now() - repliedAt < 30000;
        if (!direct && ((!followup && !/[?？]|안녕|반가|도와|같이/.test(text)) || !bot.players[sender]?.entity || distance(bot.players[sender].entity) > 10)) return;
        if (!direct && message?.direct && now() - message.at < 16000) return;
        message = { sender, text, direct, at: now() };
        planRequest?.abort();
        interaction = now();
        if (active !== 'flee') next = Math.min(next, now() + 500);
    }
    bot.on('chat', chat);
    function audienceCue(intent) {
        if (!['greet', 'explore', 'attention'].includes(intent)) return;
        audience = { intent, at: now() };
        planRequest?.abort();
        interaction = now();
        if (active !== 'flee') next = Math.min(next, now() + 800);
    }
    function think(prompt, msg, sights = []) {
        busy = true;
        const request = new AbortController();
        if (!msg) planRequest = request;
        const at = now();
        const past = msg && msg.sender === lastSender && at - repliedAt < 900000 ? history : [];
        ask(prompt, { history: past }, AbortSignal.any([request.signal, AbortSignal.timeout(45000)])).then(result => {
            if (closed || request.signal.aborted || now() - at > 45000) return;
            if (!msg) {
                landmark = sights.find(([label]) => result.includes(label))?.[1];
                planned = /줍|수집/.test(result) ? 'collect' : /관찰|동물/.test(result) ? 'observe' : 'explore';
                return;
            }
            const line = safeReply(result);
            if (!line || !bot.players[msg.sender] || bot.health <= 0 || active === 'flee') return;
            bot.chat(line);
            repliedAt = now();
            lastSender = msg.sender;
            history = [...past, { user: msg.text, assistant: line }].slice(-3);
        }).catch(() => { if (!closed && !request.signal.aborted) report('model'); })
            .finally(() => { busy = false; planRequest = null; });
    }
    function tick() {
        if (closed || !bot.entity || bot.health <= 0) return;
        const t = now();
        if (history.length && t - repliedAt >= 900000) { history = []; lastSender = ''; }
        const entities = world.getNearbyEntities(bot, 14).filter(e => e !== bot.entity);
        const danger = entities.find(e => distance(e) <= 7 && mc.isHostile(e));
        if (t < next && (!danger || active === 'flee')) return;
        if (t - audience?.at > 9000) audience = null;
        if (t - message?.at > 20000) message = null;
        const player = entities.find(e => e.type === 'player' && distance(e) < 5);
        const animal = entities.find(e => ['pig', 'sheep', 'chicken', 'cow', 'rabbit', 'cat'].includes(e.name));
        const item = entities.find(e => e.name === 'item');
        const action = choose({ danger, player: t - lastGreet > 30000 && player, animal, item, planned,
            audience: audience?.intent, message: !busy && t - lastReply > 6000 && message,
            quiet: (t - interaction) / 1000, sincePlay: (t - lastPlay) / 1000 });
        const { kind, target } = action;
        if (action.audience) audience = null;
        const previous = active;
        active = kind;
        report('action', labels[kind], kind);
        next = t + (kind === 'flee' ? 2300 : kind === 'explore' ? 8500 : 4200);
        const scene = `마인크래프트에서 체력 ${Math.ceil(bot.health)}/20, ${bot.time?.isDay ? '낮' : '밤'}, 주변 동물 ${animal?.name || '없음'}, 떨어진 물건 ${item ? '있음' : '없음'}.`;
        if (kind === 'flee') {
            planRequest?.abort();
            landmark = planned = null;
            bot.pathfinder.setGoal(new pf.goals.GoalInvert(near(target.position, 12)));
        } else if (kind === 'reply') {
            message = null;
            lastReply = t;
            const speaker = bot.players[target.sender]?.entity;
            if (speaker) face(speaker);
            if (/이리 와|이리와|같이 가|따라와/.test(target.text) && speaker && distance(speaker) < 24)
                bot.pathfinder.setGoal(near(speaker.position, 2));
            else if (/점프/.test(target.text)) {
                bot.setControlState('jump', true);
                setTimeout(() => { if (!closed) bot.setControlState('jump', false); }, 300);
            } else if (/인사/.test(target.text)) bot.swingArm();
            else if (/탐험|둘러/.test(target.text)) explore();
            think(`${scene} 직전 행동: ${labels[previous] || '접속'}. 게임 채팅에 한국어 한 문장으로 답하세요. 상대의 말: ${target.text}`, target);
        } else if (kind === 'greet' || kind === 'attention') {
            bot.pathfinder.setGoal(null);
            if (player) face(player);
            if (kind === 'greet') { bot.swingArm(); lastGreet = t; }
        } else {
            planned = null;
            if (kind === 'explore') { explore(); lastPlay = t; }
            else { face(target); bot.pathfinder.setGoal(near(target.position, kind === 'observe' ? 3 : 0)); }
            if (!busy && !message && !audience && t - interaction > 18000 && t - lastPlan > 60000) {
                lastPlan = t;
                const sights = [['숲', ['oak_log', 'birch_log', 'spruce_log']], ['꽃', ['poppy', 'dandelion']],
                    ['마을', ['bell', 'hay_block']]].map(([label, types]) => [label,
                    world.getNearestBlocks(bot, types, 22, 12).find(block => block && distance(block) > 4)])
                    .filter(([, block]) => block);
                const choices = ['탐험', ...sights.map(([label]) => label)];
                if (animal) choices.push('동물 관찰');
                if (item) choices.push('물건 줍기');
                if (choices.length > 1) think(`${scene} 다음 목표를 ${choices.join(', ')} 중 한 가지로만 답하세요.`, null, sights);
            }
        }
    }
    return { tick, audienceCue, stop() {
        closed = true;
        planRequest?.abort();
        bot.off('chat', chat);
        bot.pathfinder.setGoal(null);
        bot.clearControlStates();
        history = [];
        message = audience = null;
    } };
}
