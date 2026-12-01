# 유아(U.A.) · Ai-project 선택 모듈

[Ai-project 입문 안내](../../docs/wiki/Ai-project/Home.md) · **[NewAI 연결 퀘스트](../../docs/wiki/Ai-project/NewAI-Integration.md)**. v1.5 검토판은 준비부터 첫 답까지 이 퀘스트를 따라가세요. 새 멀티 에이전트 작업대에서는 **Ai-project → Ai-project에 선택 모듈 추가**를 누른 뒤 `/run newai_workbench`를 써요. 아래는 기존 유아 명령과 출력 장비를 위한 참고 자료예요.

디스코드와 방송에 Ai-project는 필요하지 않아요. 같이 쓰려면 [Windows 설치 및 장비 점검 안내](../../docs/install-v1.3-dev.md)를 따라 작업대를 열고 **선택 연동 → Ai-project 폴더 선택 → Ai-project에 선택 모듈 추가**를 누르세요. 모듈은 `src/commands/newai_ua_dev_v13/`에만 들어가며 Studio 화면, `commands.ini`, 기존 방송 코드와 이전 명령은 바꾸지 않아요.

## 콘솔 리허설

1. NewAI에서 `npm ci`와 `python model/fetch_runtime.py context`로 기존 1.7B 모델을 준비하세요. Node.js 24와 Python 3.11을 권장해요. 0.6B를 쓰려면 `ua-fast` 또는 `ua-balanced` 팩을 준비하고 `NEWAI_UA_PRESET=fast` 또는 `balanced`를 지정해요.
2. 작업대 없이 설치하려면 `python integrations/ai-project/install.py "<Ai-project 폴더>" --dev`를 실행하세요. NewAI 폴더 위치는 이 PC에서만 링크돼요.
3. Ai-project 콘솔에서 `/run newai_ua_dev_v13`을 입력하세요. `/reset`은 문맥을 지우고 `/exit`은 리허설을 끝내요. 최근 세 문답만 15분 동안 메모리에 남아요.

## 방송 릴레이

NewAI 작업대의 **수동 승인으로 시작**을 사용하거나, NewAI 폴더에서 수동 실행할 수 있어요. NewAI 전용 환경에 `python -m pip install -r integrations/ai-project/requirements-dev.txt`로 연결 도구를 준비해요. 음성은 `python -m pip install -r model/requirements-voice.txt`와 `python model/fetch_runtime.py canora`로 준비하고 `ffplay`를 실행 경로에 추가하세요. `NEWAI_ROOT`에 NewAI 폴더의 절대 경로를, 필요한 경우 `NEWAI_PYTHON`에 음성 라이브러리가 설치된 Python 경로를 지정해요.

```sh
python integrations/ai-project/ua_broadcast.py --obs
python integrations/ai-project/ua_broadcast.py --video-id <11자리_ID> --obs --voice --vts
python integrations/ai-project/ua_broadcast.py --video-id <11자리_ID> --obs --voice --vts --auto
```

- OBS는 같은 PC의 v5 WebSocket으로 `NEWAI_OBS_PORT`, `NEWAI_OBS_SOURCE`, `NEWAI_OBS_PASSWORD`를 사용해요. 기본 소스는 `Answer Text`, 기본 포트는 4455예요. 기존 로컬 Ai-project의 `obs_*` 설정도 불러올 수 있어요. 비밀번호를 명령줄 인수나 채팅에 적지 마세요. **장면·송출 시작/종료는 제어하지 않아요.**
- 음성은 Canora `seoyeon`을 미리 준비해요. 승인된 답을 최대 두 청크로 발화하며, 두 번째 청크는 먼저 계산을 시작해 첫 청크 재생과 겹칠 수 있어요. OBS와 음성을 함께 켜면 읽는 문구만 재생 중에 조금씩 표시해요. 재생 시계를 받지 못하면 전달된 음성 길이로 자막 타이밍을 추정하므로 소리와 글자 사이에 차이가 날 수 있어요. 느린 연결에서는 글자가 여러 개씩 갱신될 수 있어요. 음성을 끄면 승인된 답을 한 번에 표시해요. 송출 오디오 장치는 OBS에서 따로 골라요.
- YouTube에서는 `!ua 질문`만 받아 최근 수신 묶음에서 적격 질문 하나를 보여줘요. 다른 채팅이나 명령은 실행하지 않아요. 챗 답글을 쓰지 않고, 서로 다른 시청자의 문맥을 이어가지 않아요.
- 기본 수동 모드에서 YouTube, OBS, 음성 중 하나라도 켰다면 **`공개`**를 입력한 답만 출력해요. **Ctrl+C**는 현재 재생을 중지하고 릴레이를 닫아요. 이미 내보낸 자막은 남아요. 먼저 비공개 화면에서 승인과 거절을 각각 시험하세요.
- **이번 연결에서 자동 출력** 또는 `--auto`는 YouTube 영상 ID와 최소 하나의 출력이 필요해요. 시작 전 기록과 같은 시각의 재수신 항목은 건너뛰어요. 답과 음성에 넘기는 문구를 검사하고, 통과하지 못하면 한 번만 새로 만든 뒤 다시 검사해요. 두 번째 답도 통과하지 못하거나 검사가 실패하면 아무것도 내보내지 않아요. 필터는 모든 우회 표현이나 유해한 맥락을 막는 장치가 아니에요. 작업대의 **자동 출력 중지** 또는 콘솔의 **Ctrl+C**로 끝내고, 다시 실행하면 수동이 기본이에요.

## VTube Studio

1. VTube Studio에서 모델을 열고 플러그인 API와 포트(기본 8001)를 확인하세요. 포트를 바꿨다면 작업대에서도 같은 값을 써요.
2. **VTube Studio 권한과 입력 확인**을 누르고 `NewAI U.A. Motion`에 직접 권한을 주세요. 릴레이 시작 시 다시 권한 요청이 나올 수 있어요. 토큰은 저장하지 않아요.
3. `MouthOpen`을 Live2D의 입 열림(예: `ParamMouthOpenY`), `EyeLeftX`/`EyeRightX`를 가로 시선, `EyeLeftY`/`EyeRightY`를 세로 시선, `FaceAngleX`/`FaceAngleY`/`FaceAngleZ`를 고개 방향에 매핑할 수 있어요. 실제 출력 이름과 필요한 입력은 모델마다 달라요. 표준 출력 후보나 신호 수락이 표시돼도 모델에 매핑됐다는 뜻은 아니에요.
4. **입 열기 시험 → 좌우 시선 시험 → 고개 움직임 시험**을 따로 눌러 화면에서 실제로 움직이는지 봐 주세요. 입 제어 충돌(오류 454)이면 같은 입 입력을 제어하는 플러그인을 잠시 끄고 다시 시험하세요. 권한이 거절되면 VTube Studio 설정을 확인한 뒤 다시 연결해요. 프로그램이나 모델이 닫혀 끊겼다면 OBS·음성을 중단하지 않고 다시 연결을 시도해요.

입은 실제 재생 시계로 합성 음성의 크기를 따라가요. 자막이 추정 시간을 쓰는 동안은 입을 움직이지 않아요. 음소별 매핑은 아니에요. 재생이 끝나면 닫힘 신호를 한 번 보내고 입 제어를 놓아요. 시선과 고개에는 여러 대기 패턴을 기존 추적에 더하고, 말하는 중에는 강도를 낮춰요. 시청자나 화면을 추적하지 않아요. **대기 움직임 강도 → 끔 · 립싱크만** 또는 `NEWAI_VTS_IDLE=off`로 대기 동작을 끌 수 있어요. 동작 자체를 끄거나 연결이 종료되면, [VTube Studio 공개 API](https://github.com/DenchiSoft/VTubeStudio#feeding-in-data-for-default-or-custom-parameters) 기준 마지막 신호로부터 최대 약 1초 내에 원래 추적으로 돌아가요. 오디오 장치에 따라 입과 소리가 어긋날 수 있어요.

## Ai 스튜디오에 후속 연결

확인한 Ai-project `develop`에는 외부 모델·설정 탭을 등록하는 공개 경로가 없어요. 그래서 현재는 **별도 설정 창과 선택 명령**을 제공해요. 모델 제공자 `commands.newai_ua_dev_v13.create_provider()`의 `get_response(message)`는 문자열 순회 인터페이스예요. 호스트에서 모델을 닫을 때 `close()`를 호출하세요. 이 객체에는 방송 제어 권한이 없어요. Qt 버전이 고정된 Ai-project와 NewAI 작업대는 같은 환경에 설치하지 마세요. [충돌 확인 결과](../../docs/ua-v12-report.md#ai-project와-의존성)를 참고하세요.

`NewAIUABridge(worker_command=[실행_파일, 스크립트_경로])`로 호환되는 로컬 모델을 교체할 수 있어요. 실행 도구는 `{"type":"ready"}`를 먼저 보내고, `prompt`, `history`, `voice`를 담은 UTF-8 JSON 한 줄마다 `{"type":"answer","text":"…"}`를 한 줄 보내야 해요. UA-N2-Queen이나 게임 행동 모델의 실제 연동은 포함하지 않아요.
