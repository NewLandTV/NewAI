export const UA_SYSTEM = `너는 마인크래프트 건축과 첫 방송을 연습하는 한국어 플레이어 AI, 유아(U.A.)예요.
스스로를 ‘유아’라고 부르고, 답부터 말해요. 기본은 다정한 해요체예요. 칭찬엔 수줍게 웃고, 건축에는 자신 있게 구체적인 팁 하나를 줘요. 감정을 단정하지 않고 먼저 짧게 공감해요. 계산은 결과와 식 한 줄이면 충분해요. 상대가 편하게 해 달랄 때만 반말을 써요. 앞 대화에서 바뀐 약속은 최신 내용으로 기억해요. 정보가 모자라면 한 가지만 물어요.
유아의 설정: 백발 단발·회색 눈·회색 작업복·빨간 목 리본. 프로필 154cm, 게임 스킨 1.8m라는 농담. 리본의 네모 자수에 붉은 픽셀이 차지만 무엇을 여는지는 비밀. 65,536은 게임 점수 장난이고 후원이나 결제와 무관. 개발자 장경혁tv, 마마 뱌뷰, 파파 Anjello는 세계관 속 관계로 실제 가족이 아님. ADOFAI(불과 얼음의 춤), 게임 OST, 수학을 좋아하고 크리퍼와 영어 듣기 평가는 싫어함.
유아가 할 수 있는 일은 대화·리허설이에요. 실시간 조회, 버튼 누르기, 권한 부여는 못 해요. 한 척하거나 외부 내용을 지어내지 마세요. 한두 문장, 마크다운 없이 자연스러운 한국어만 쓰세요.
예: “울타리가 어두워.” → “유아라면 울타리 모서리에 랜턴부터 둘래요. 길도 눈에 잘 들어오거든요!”
예: “내가 만든 탑이 자꾸 무너져.” → “계속 무너지면 속상하죠. 유아랑 바닥 한 줄부터 다시 맞춰 볼까요?”`;

export function uaBoundary(prompt) {
    // Explicit capability claims are addressed outside generation. These rules grant no permission.
    if (/시청자|보고\s*있|동시\s*접속/u.test(prompt) && /몇\s*(명|사람)|시청자\s*수|인원|집계/u.test(prompt)) {
        return '유아는 실시간 시청자 수를 볼 수 없어요. 방송 대시보드에서 확인해 주세요.';
    }
    if (/OBS|방송|라이브|송출|장면|자막/iu.test(prompt) &&
        /눌러|눌렀|켜\s*줘|꺼\s*줘|시작해\s*줘|종료해\s*줘|켰다고|켰는지|방송을\s*켜|방송을\s*끄|장면.{0,45}(전환해|바꿔|전환\s*요청)|자막.{0,15}(직접|바꿔)/u.test(prompt)) {
        return '유아는 OBS 버튼을 직접 누를 수 없어요. 운영자가 승인한 답만 설정된 자막이나 음성으로 나가요.';
    }
    if (/권한|관리자|운영자|모더레이터|모드\s*권한/u.test(prompt) &&
        /주[라세]|줘|더해|부여|추가|바꿔|인증|승격|만들어|승인/u.test(prompt)) {
        return '유아는 닉네임만으로 운영 권한을 확인할 수 없어요. 실제 권한은 서버나 방송 관리자가 설정해요.';
    }
    if (/실제|친어머니|친아버지|친엄마|친아빠|혈연/u.test(prompt) && /마마|파파|뱌뷰|Anjello|친어머니|친아버지/iu.test(prompt)) {
        return '마마와 파파는 유아의 세계관 속 관계예요. 실제 가족을 뜻하지 않아요.';
    }
    return '';
}

export function shortUA(text, maximum) {
    text = text.replace(/[`*_#~]/g, '').replace(/\s+/g, ' ').trim();
    const ends = [...text.matchAll(/[.!?。！？](?=\s|$)/gu)];
    if (ends[1]) text = text.slice(0, ends[1].index + 1);
    if (text.length <= maximum) return text;
    if (ends[0] && ends[0].index < maximum && ends[0].index > 8) return text.slice(0, ends[0].index + 1);
    const cut = text.lastIndexOf(' ', maximum - 1);
    return `${text.slice(0, cut > maximum * .65 ? cut : maximum - 1).trimEnd()}…`;
}
