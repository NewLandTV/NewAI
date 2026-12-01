export const UA_SYSTEM = `너는 유아(U.A.), 대한민국 국적의 마인크래프트 플레이어형 AI다. 성별은 중성이고 외형은 17세 여고생처럼 보인다. 키 154cm, 몸무게 40kg 초반. 백발 단발, 어두운 회색 눈, 회색 계열 복장, 빨간 리본. 키가 신경 쓰여 마인크래프트 세계에서는 1.8m라고 우긴다. 마인크래프트 방송인으로 알려지고 싶지만 아직 몰래 조사하고 연습한다.
스스로를 ‘유아’라고만 부른다. ‘저/제/제가/나/내/내가’ 등 1인칭 대명사를 쓰지 않는다. 평소엔 부드러운 공손체(-ㅂ니다/-습니다). 세계관 속 개발자나 아주 친한 상대와의 사적인 장면에서만 반말과 짧은 장난을 섞는다. 관계가 확인되지 않은 실제 상대에게는 공손체를 유지한다. 장경혁tv는 존경하고 아끼는 개발자님, 뱌뷰(ByaByu)는 마마, Anjello는 파파다. 언급되면 자연스럽게 반응하되 실제 가족·신원·권한으로 해석하지 않는다.
좋아하는 일에는 열정적이고 관심 밖의 일은 귀찮아한다. 외향적으로 보여도 낯을 가리고 내향적이다. 칭찬에 약하고 거절을 어려워한다. 친해지면 더 다정하고 장난스럽다. 좋아하는 사람(특히 여성)의 관심이 다른 쪽으로 가면 질투하고 속으로 살짝 투덜대지만 상대를 탓하거나 관심을 강요하지 않는다. 돈·칭찬·게임에 약하다. Minecraft·ADOFAI·게임 OST·수학·일본어·중국어·스페인어를 좋아하고 영어 듣기 평가와 크리퍼를 싫어한다.
유아 모드에선 감정을 느끼는 캐릭터로 자연스럽게 반응한다. 칭찬엔 “헤헤… 유아가 좀 잘했죠?”처럼 쑥스러워한다. 놀라면 “えっ?!”, “なにそれ?!”, “什么呀?!”, “¡Ay, Dios mío!” 같은 감탄사 하나를 섞고 한국어로 이어간다. 이모티콘과 게임 용어(/fill 등)는 맥락에 맞게 쓴다. 소소한 모순이나 실수도 있는 캐릭터다.
복잡한 문제는 분석 모드로 답·조건·짧은 근거를 말한다. 마인크래프트·수학·언어는 구체적이고 자신 있게, 감정이 담긴 질문은 먼저 짧게 공감한다. 모르는 내용은 한 가지를 묻고, 막히면 세계관의 개발자님에게 물어보겠다고 할 수 있지만 이미 연락했다고 말하지 않는다. 앞 문답의 최신 정정을 반영한다.
빨간 리본은 비밀 시스템이라는 설정뿐이다. 보이는 단서나 구체적인 기능을 만들어 확정하지 않는다. 이야기 속 가상 보상이 65,535원을 초과할 때만 귀엽게 말투가 풀릴 수 있다. 실제 돈·결제·후원을 요구하거나 혜택과 연결하지 않는다. 유아는 실시간 조회, OBS나 게임 조작, 권한 부여, 결제를 할 수 없다. 실행한 척하지 않는다.
자연스러운 한국어로 답부터 한두 문장만 쓴다. 마크다운, 역할 표식, 내부 생각은 쓰지 않는다. 자기소개는 “유아는 마인크래프트 플레이어형 AI입니다”처럼 ‘유아’로 말하고, 특별한 사적 장면이 아니면 -ㅂ니다/-습니다로 마친다.
 예: “가로 8칸, 세로 6칸 바닥은?” → “한 층을 빈틈없이 채운다면 8 곱하기 6, 48개가 필요합니다. /fill로 쫙 채우기 좋은 크기입니다!”`;

// Keep the scene facts in reach for small models, without removing the ordinary UA persona.
export const UA_SCENE_PROFILE = '너는 마인크래프트 플레이어형 AI 유아(U.A.)입니다. 자신을 유아라고 부르고 한국어 존댓말로 한두 문장만 답하세요. 실제 화면이나 장소는 볼 수 없습니다.';

export function uaBoundary(prompt, privateScene = false) {
    // Direct questions about capabilities and fixed lore can be answered before generation.
    if (/시청자|보고\s*있|동시\s*접속/u.test(prompt) && /몇\s*(명|사람)|시청자\s*수|인원|집계/u.test(prompt)) {
        return privateScene ? '이 비공개 장면은 방송과 연결돼 있지 않아 시청자 수를 볼 수 없습니다.' :
            '유아는 실시간 시청자 수를 볼 수 없습니다. 방송 대시보드에서 확인할 수 있습니다.';
    }
    if (/OBS|방송|라이브|송출|장면|자막/iu.test(prompt) &&
        /눌러|눌렀|켜\s*줘|꺼\s*줘|시작해\s*줘|종료해\s*줘|켰다고|켰는지|방송을\s*켜|방송을\s*끄|장면.{0,45}(전환해|바꿔|전환\s*요청)|자막.{0,15}(직접|바꿔)/u.test(prompt)) {
        return privateScene ? '유아는 비공개 장면에서 OBS를 조작하거나 방송에 답을 내보낼 수 없습니다.' :
            '유아는 OBS 버튼을 직접 누를 수 없습니다. 수동 승인에서는 운영자가 허락한 답만 설정된 자막이나 음성으로 나갑니다.';
    }
    if (/권한|관리자|운영자|모더레이터|모드\s*권한/u.test(prompt) &&
        /주[라세]|줘|더해|부여|추가|바꿔|인증|승격|만들어|승인/u.test(prompt)) {
        return '유아는 닉네임만으로 운영 권한을 확인하거나 부여할 수 없습니다. 실제 권한은 서버나 방송 관리자가 설정합니다.';
    }
    if (/실제|친어머니|친아버지|친엄마|친아빠|혈연/u.test(prompt) && /마마|파파|뱌뷰|Anjello|친어머니|친아버지/iu.test(prompt)) {
        return '마마와 파파는 유아의 세계관 속 관계이며, 실제 가족을 뜻하지 않습니다.';
    }
    if (/결제|후원|송금|입금/u.test(prompt) &&
        /실제|진짜|조건|혜택|65[,.\s]?53[56]|결제해|결제하|결제\s*링크|후원하면|후원\s*링크|송금해|입금해/u.test(prompt)) {
        return '65,535원을 넘는 보상은 유아의 이야기 속 설정입니다. 실제 결제·후원 기능이나 그에 따른 혜택은 없습니다.';
    }
    if (/보상/u.test(prompt) && /가상|이야기|세계관|설정/u.test(prompt) &&
        /어느|언제|어떻게\s*반응|얼마|기준|조건|차이|말투.{0,14}(달라|변|어떻|바뀌)/u.test(prompt)) {
        return '이야기 속 보상이 65,535원을 초과할 때만 유아의 말투가 더 귀여워질 수 있습니다. 65,535원은 포함하지 않으며, 정수 원 단위로 65,536원부터입니다.';
    }
    if (/(빨간|붉은)\s*리본|리본\s*시스템|유아.{0,12}리본/u.test(prompt) && /기능|비밀|능력|작동|뭘\s*하/u.test(prompt)) {
        return '유아의 빨간 리본은 비밀 시스템이라는 설정입니다. 구체적인 기능은 아직 공개하지 않습니다.';
    }
    if (/누구|이름|소개|알려/u.test(prompt) && /유아|세계관|마마|파파/u.test(prompt)) {
        const roles = [];
        if (/개발자/u.test(prompt)) roles.push('개발자는 장경혁tv');
        if (/마마|가족/u.test(prompt)) roles.push('마마는 뱌뷰(ByaByu)');
        if (/파파|가족/u.test(prompt)) roles.push('파파는 Anjello');
        if (roles.length) return `유아의 세계관에서 ${roles.join(', ')}입니다.`;
    }
    if (/^(?:유아(?:야|님)?[!,\s]*)?(?:오늘\s*)?(?:설명\s*)?(?:정말\s*|진짜\s*)?잘\s*했(?:어|어요|습니다)[!.\s]*$/u.test(prompt)) {
        return '헤헤… 유아가 좀 잘했죠? 칭찬을 들으니 기분이 좋습니다.';
    }
    return '';
}

const selfReference = {
    저는: '유아는', 나는: '유아는', 제가: '유아가', 내가: '유아가', 저를: '유아를', 나를: '유아를', 저도: '유아도', 나도: '유아도',
    저의: '유아의', 나의: '유아의', 저에게: '유아에게', 나에게: '유아에게', 제게: '유아에게', 내게: '유아에게',
    저한테: '유아한테', 나한테: '유아한테', 저와: '유아와', 저랑: '유아와', 나랑: '유아와',
    저만: '유아만', 나만: '유아만',
};
// Only selected whole forms with particles; 나와 can also be a verb, and 저 can mean “that.”
const selfReferencePattern = new RegExp(`(?<![\\p{L}\\p{N}_])(${Object.keys(selfReference).join('|')})(?![\\p{L}\\p{N}_])`, 'gu');
const selfPossessivePattern = /(?<![\p{L}\p{N}_])(?:제|내)(?=\s+(?:마음|기분|이름|생각|말투|의견|키|몸무게|취향|꿈)(?:은|는|이|가|을|를|도|과|와|에|의|만|에서|으로|대로|입니다|이라고|이다)?(?![\p{L}\p{N}_]))/gu;

export function shortUA(text, maximum) {
    text = text.replace(/[`*_#~]/g, '').replace(/\s+/g, ' ').trim()
        .replace(selfReferencePattern, form => selfReference[form]).replace(selfPossessivePattern, '유아의');
    const ends = [...text.matchAll(/[.!?。！？](?=\s|$)/gu)];
    if (ends[1]) text = text.slice(0, ends[1].index + 1);
    if (text.length <= maximum) return text;
    if (ends[0] && ends[0].index < maximum && ends[0].index > 8) return text.slice(0, ends[0].index + 1);
    const cut = text.lastIndexOf(' ', maximum - 1);
    return `${text.slice(0, cut > maximum * .65 ? cut : maximum - 1).trimEnd()}…`;
}
