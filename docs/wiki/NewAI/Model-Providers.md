# 퀘스트 2 · 유아는 그대로, 모델만 바꾸기

[NewAI 홈](Home.md) · [이전: 첫 대화](Quick-Start.md) · [문제 해결](Troubleshooting.md#외부-모델)

**목표:** [내장 모델로 첫 답](Quick-Start.md)을 받아 본 뒤, 유아의 캐릭터는 그대로 두고 답을 만드는 모델만 바꿔요. 이 퀘스트는 Ai-project의 원래 모델이나 독립 실행 디스코드의 기본 모델을 바꾸지 않아요.

## 1. Ollama만 먼저 시험하기

1. [Ollama 공식 시작 안내](https://docs.ollama.com/quickstart)를 따라 설치하고 **Ollama 앱**을 열어 둬요. NewAI와 Ollama는 같은 PC에서 실행해요. 아래 명령은 Windows PowerShell에 한 줄씩 입력해요.

   ```powershell
   ollama pull exaone3.5:2.4b
   ollama list
   ollama run exaone3.5:2.4b
   ```

2. 목록에 **`exaone3.5:2.4b`**가 있는지 보고, 대화 프롬프트에 `안녕하세요. 한 문장으로 인사해 주세요.`를 보내요. 답이 오면 `/bye`로 대화만 닫고 Ollama는 계속 켜 둬요. 여기서는 모델 자체를 시험하는 중이라 유아 말투가 나올 필요는 없어요.
3. [EXAONE 3.5 2.4B 모델 카드와 라이선스](https://ollama.com/library/exaone3.5:2.4b)를 확인해요. 예제는 이 PC의 비공개 시험용이에요. 방송이나 상업적 사용에 앞서 그 모델의 이용 조건을 확인하세요.

**확인:** Ollama에서 답이 오기 전에는 NewAI 설정을 바꾸지 않아요. `ollama`를 찾을 수 없다면 설치 후 PowerShell을 새로 열어요. 앱을 열었는데도 연결이 안 된다면 [문제 해결](Troubleshooting.md#외부-모델)부터 보세요.

## 2. 유아가 쓸 모델만 지정하기

1. **모델 연결 → 새 연결 등록**에서 **Ollama**를 고르고 `http://127.0.0.1:11434`를 확인해요. 연결 ID는 장면이 이 연결을 다시 찾을 때 써요. 이해하기 쉬운 표시 이름을 따로 붙일 수 있어요.
2. **연결 설정 저장** 후 **연결 확인 · 목록 갱신**을 누르세요. 목록에서 `exaone3.5:2.4b`를 골라 **고정 질문으로 답변 시험**을 눌러요. 목록이 보이는 것과 모델이 실제 답을 주는 것은 별개예요.
3. 장면에서만 쓸 때는 **SMD 장면 → 모델·입출력 선택**에서 그 연결과 모델을 골라요. 기존 연결에도 쓸 때는 **에이전트 → 유아(U.A.)**에서 모델 연결과 모델 이름을 선택하고 **에이전트 저장**을 눌러요. 기존 Discord·Ai-project·방송은 공통 처리와 연결을 다시 열면 이 선택을 적용해요.

### 설정 파일을 직접 편집하고 싶다면

**개인 설정 저장** 후 파일 탐색기 주소 칸에 `%LOCALAPPDATA%\NewAI`를 붙여 넣고 `workbench.json`을 찾으세요. macOS/Linux의 기본 위치는 `~/.config/newai/workbench.json`이에요. 다른 이름으로 복사해 백업하고, 원본의 기존 항목에 필요한 부분만 합쳐요. 예를 들어:

   ```json
   {
     "providers": {
       "ollama_local": {"type": "ollama", "url": "http://127.0.0.1:11434"}
     },
     "ua_model": {"provider": "ollama_local", "id": "exaone3.5:2.4b"}
   }
   ```

`providers`에는 연결만, `ua_model`이나 에이전트의 `model`에는 선택한 연결과 모델 이름만 적어요. `agents`·Discord·방송 설정은 지우지 마세요. [전체 형태 예시](../../../integrations/ai-project/providers.example.json).

- UTF-8로 저장하면 열린 작업대의 목록에 반영돼요. 화면도 편집 중이라면 **파일 설정 적용**과 **화면 수정 유지** 중 골라요. 화면 수정을 유지해도 다시 저장하기 전에는 파일에 쓰지 않아요.
- 파일에 오류가 있으면 현재 설정을 유지하고 파일을 덮어쓰지 않아요. **모델 연결**에서 오류를 확인하고, 필요하면 같은 폴더의 `workbench.last-good.json`을 확인해 정상 내용으로 복원하세요. 이미 진행 중인 요청은 시작할 때의 선택을 써요.
- JSON 문법만 따로 확인하려면 새 PowerShell에서 아래 한 줄을 실행해요. 문법이 맞아도 모델 이름이나 연결 설정이 잘못됐다면 작업대에서 오류를 알려 줘요.

```powershell
Get-Content -Raw -Encoding UTF8 "$env:LOCALAPPDATA\NewAI\workbench.json" | ConvertFrom-Json -ErrorAction Stop | Out-Null
```

## 3. 연결을 확인하기

**연결 확인**은 모델 목록만 요청해요. **고정 질문으로 답변 시험**까지 성공해야 답을 만드는 것을 확인한 거예요. 내장 모델은 **내장 모델 열기 시험** 및 답변 시험에서 요청한 실행 장치와 실제 장치가 따로 보여요. 에이전트에 저장해 둔 모델을 별도로 확인할 때만 아래 콘솔 점검을 쓰세요.

**공통 처리를 켠 채로** `NewAI.cmd`가 들어 있는 폴더를 PowerShell에서 열고 다음을 한 줄씩 실행하세요. 작업대를 하나만 켰을 때의 예시예요.

```powershell
$env:NEWAI_ROOT = (Get-Location).Path
$session = Get-ChildItem -LiteralPath "$env:LOCALAPPDATA\NewAI" -Filter 'workbench-*.session' |
  Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $session) { throw 'NewAI에서 공통 처리를 먼저 시작하세요.' }
$env:NEWAI_SERVICE_TICKET = $session.FullName
$python = '.\.venv\Scripts\python.exe'
& $python integrations\ai-project\ua_studio_task.py provider ua
& $python integrations\ai-project\ua_studio_task.py provider ua --list
```

- Python을 따로 선택했다면 `$python`을 이번 작업대가 준비한 `.venv-…\Scripts\python.exe` 경로로 바꿔요. 작업대가 여러 개라면 쓰려는 창 하나만 켜고 다시 확인하세요. 연결 파일을 열거나 그 내용을 공유할 필요는 없어요.
- **완료 조건:** `provider`가 `ollama_local`, `model`이 `exaone3.5:2.4b`, `remote`가 `false`이고 시험 답도 와요. 목록 지원 시 `catalog`는 `listed`이고, `--list`의 `ids`에 정확한 이름이 보여요. 다른 에이전트는 `ua` 대신 해당 `id`를 써요.
- **돌아가기:** 에이전트나 장면의 연결을 **내장 Qwen**으로 바꾸세요. 내장 모델 파일이 없다면 실행 준비에서 모델을 준비해요. 기존 연동은 공통 처리와 각 프로그램의 연결을 닫았다 다시 열어야 새 설정이 적용돼요.

## 보너스 · OpenAI 호환 모델을 같은 PC에서 연결

이미 **OpenAI 호환 채팅**을 제공하는 프로그램을 쓰고 있다면 **OpenAI 호환 (같은 PC)**을 고르세요. 주소와 모델 이름은 그 프로그램이 보여 주는 값을 넣어요. 아래는 파일에 직접 적을 때의 **예시**예요. 주소를 적는다고 프로그램이나 모델이 설치되지는 않아요.

```json
{
  "providers": {
    "compatible_local": {"type": "openai-compatible", "url": "http://127.0.0.1:1234/v1"}
  },
  "ua_model": {"provider": "compatible_local", "id": "example-model"}
}
```

- 주소는 `/v1`이 포함된 **기본 주소**로 적고 `/chat/completions`나 `/models`를 끝에 붙이지 않아요. 제공자가 이 채팅 방식과 맞는지 먼저 확인해요.
- 목록을 제공하지 않는 연결은 **모델 목록 없이 이름 직접 입력**을 선택하세요. 이때도 정확한 이름으로 답변을 따로 시험해야 해요.

## 선택 · OpenAI API 또는 Gemini API

**모델 연결 → 새 연결 등록**에서 OpenAI API 또는 Gemini API를 골라요. 공식 주소는 고정돼 있어요. 해당 제공자의 키를 입력하고 **이 연결에 질문·가상 상황·캐릭터 지침 보내기 허용**을 켠 연결에서만 목록과 답변을 시험할 수 있어요. OpenAI는 Chat Completions로 텍스트 답을 만드는 모델, Gemini는 `generateContent` 모델을 선택하세요. 목록에 있다고 해서 모든 모델이 텍스트 답변을 지원하지는 않으니 답변을 따로 시험하세요.

- **연결 설정 저장** 때 입력한 키는 이번 작업대에만 남아요. 다음 실행에도 쓰려면 등록한 연결의 **연결 설정 편집 → OS 보관함에 키 저장**을 직접 누르세요(Windows/macOS). 주소나 설정 파일, 장면에 키를 적지 마세요.
- 장면 요청은 이번 질문(마이크라면 인식한 글), 켜 둔 가상 상황, 캐릭터 지침만 외부로 보내요. 원본 음성과 이전 장면 답변은 보내지 않아요. 이전 Discord·Ai-project 연동의 대화 방식은 그대로이며, 지정한 제공자가 기존 문맥을 받을 수 있어요.
- 기존에 파일로 등록한 다른 외부 HTTPS 연결은 계속 쓸 수 있어요. 그 파일에 `"allow_remote": true`가 있어야 해요. 저장 여부와 별개로 외부 업체 및 로컬 모델 프로그램 자체의 기록 정책은 확인하세요. 외부 전송을 끈 뒤에는 기존 연동에서도 중지되도록 공통 처리를 다시 시작하세요.
- 기존의 `"key_env": "NEWAI_MODEL_KEY_LAB"` 방식도 사용할 수 있어요. 파일에는 그 이름만 적고, 키 값은 별도로 설정하세요.

**검증 범위:** 이 개발 변경에서는 네 제공자 요청 형식과 오류 처리를 모의 연결로 확인했어요. 실제 OpenAI·Gemini 계정이나 Ollama 모델에 새 요청을 보내지는 않았어요. [다음: SMD 장면](SMD-Scenes.md) · [CUDA](CUDA.md) · [Ai-project에서 사용](../Ai-project/NewAI-Integration.md)
