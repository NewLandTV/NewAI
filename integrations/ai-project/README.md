# 유아(U.A.) · Ai-project 선택 모듈

Windows의 [처음 설치 안내](../../docs/install-v1.1-dev.md)를 따라 작업대를 열고 **앱 연동 → Ai-project 폴더 선택 → 선택 모듈 추가**를 누르세요. 모듈은 `src/commands/newai_ua_dev/`에만 들어가며 Studio 화면, `commands.ini`, 기존 방송 코드와 이전 `/run newai_ua`를 바꾸지 않아요.

## 콘솔 리허설

1. NewAI에서 `npm ci`와 `python model/fetch_runtime.py context`로 기존 1.7B 모델을 준비하세요. Node.js 24와 Python 3.11을 권장해요. 0.6B를 쓰려면 `ua-fast` 또는 `ua-balanced` 팩을 준비하고 `NEWAI_UA_PRESET=fast` 또는 `balanced`를 지정해요.
2. 작업대 없이 설치하려면 `python integrations/ai-project/install.py "<Ai-project 폴더>" --dev`를 실행하세요. NewAI 폴더 위치는 이 PC에서만 링크돼요.
3. Ai-project 콘솔에서 `/run newai_ua_dev`를 입력하세요. `/reset`은 문맥을 지우고 `/exit`은 리허설을 끝내요. 최근 세 문답만 15분 동안 메모리에 남아요.

## 방송 릴레이

NewAI 작업대의 **승인형 방송 리허설 열기**를 사용하거나, NewAI 폴더에서 수동 실행할 수 있어요. `python -m pip install -r integrations/ai-project/requirements-dev.txt`로 연결 도구를 준비해요. 음성은 `python -m pip install -r model/requirements-voice.txt`와 `python model/fetch_runtime.py canora`로 준비하고 `ffplay`를 실행 경로에 추가하세요. `NEWAI_ROOT`에 NewAI 폴더의 절대 경로를, 필요한 경우 `NEWAI_PYTHON`에 음성 라이브러리가 설치된 Python 경로를 지정해요.

```sh
python integrations/ai-project/ua_broadcast.py --obs
python integrations/ai-project/ua_broadcast.py --video-id <11자리_ID> --obs --voice --vts
```

- OBS는 같은 PC의 v5 WebSocket으로 `NEWAI_OBS_PORT`, `NEWAI_OBS_SOURCE`, `NEWAI_OBS_PASSWORD`를 사용해요. 기본 소스는 `Answer Text`, 기본 포트는 4455예요. 기존 로컬 Ai-project의 `obs_*` 설정도 불러올 수 있어요. 비밀번호를 명령줄 인수나 채팅에 적지 마세요. **장면·송출 시작/종료는 제어하지 않아요.**
- 음성은 Canora `seoyeon`을 미리 준비해요. 준비 중에는 소리가 나가지 않아요. 승인 뒤 첫 문장부터 재생하고, 다음 문장은 그동안 준비해요. 방송에 내보낼 오디오 장치는 OBS에서 따로 골라요.
- YouTube에서는 `!ua 질문`만 받아 최근 수신 묶음에서 적격 질문 하나를 보여줘요. 다른 채팅이나 명령은 실행하지 않아요. 챗 답글을 쓰지 않고, 서로 다른 시청자의 문맥을 이어가지 않아요.
- YouTube, OBS, 음성 중 하나라도 켰다면 **`공개`**를 입력한 답만 출력해요. 그 외 입력은 건너뛰어요. **Ctrl+C**는 현재 재생을 중지하고 릴레이를 닫아요. 이미 내보낸 자막은 남아요. 먼저 비공개 화면에서 승인과 거절을 각각 시험하세요.

## VTube Studio

1. VTube Studio에서 모델을 열고 플러그인 API와 포트(기본 8001)를 확인하세요. 포트를 바꿨다면 작업대에서도 같은 값을 써요.
2. **VTube Studio 권한과 입력 확인**을 누르고 `NewAI U.A. Motion`에 직접 권한을 주세요. 릴레이 시작 시 다시 권한 요청이 나올 수 있어요. 토큰은 저장하지 않아요.
3. `MouthOpen`을 Live2D의 입 열림(예: `ParamMouthOpenY`), `EyeLeftX`/`EyeRightX`를 가로 시선, `FaceAngleX`/`FaceAngleY`를 고개 방향에 매핑하세요. 실제 출력 이름은 모델마다 달라요. 같은 입력을 제어하는 다른 플러그인은 끄고 비공개로 시험하세요.

입은 음소가 아니라 승인된 PCM의 크기를 따라가고, 시선과 고개는 작은 반복 움직임이에요. 시청자나 화면을 추적하지 않아요. 오디오 장치에 따라 입과 소리가 어긋날 수 있고, 매핑이 없으면 움직이지 않아요. 재생이 끝나면 원래 추적으로 돌아가요. [VTube Studio 공개 API](https://github.com/DenchiSoft/VTubeStudio#feeding-in-data-for-default-or-custom-parameters)를 사용해요.

## Ai 스튜디오에 후속 연결

확인한 Ai-project `develop`에는 외부 모델·설정 탭을 등록하는 공개 경로가 없어요. 그래서 현재는 **별도 설정 창과 선택 명령**을 제공해요. 추후 호스트 모델 화면은 `commands.newai_ua_dev.create_provider()`에, 설정 화면은 NewAI 쪽 `ua_studio.create_panel(parent)`에 연결할 수 있어요. 모델의 `get_response(message)`는 문자열 순회 인터페이스예요. 호스트에서 모델을 닫을 때 `close()`를 호출하세요. 이 모델 객체에는 방송 제어 권한이 없어요.

`NewAIUABridge(worker_command=[실행_파일, 스크립트_경로])`로 호환되는 로컬 모델을 교체할 수 있어요. 실행 도구는 `{"type":"ready"}`를 먼저 보내고, `prompt`, `history`, `voice`를 담은 UTF-8 JSON 한 줄마다 `{"type":"answer","text":"…"}`를 한 줄 보내야 해요. UA-N2-Queen이나 게임 행동 모델의 실제 연동은 포함하지 않아요.
