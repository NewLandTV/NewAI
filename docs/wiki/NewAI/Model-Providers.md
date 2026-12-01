# 퀘스트 2 · 유아는 그대로, 모델만 바꾸기

[NewAI 홈](Home.md) · [이전: 첫 대화](Quick-Start.md) · [문제 해결](Troubleshooting.md#외부-모델)

**목표:** 먼저 [내장 모델로 첫 답](Quick-Start.md)을 받은 뒤, 같은 유아에게 Ollama의 로컬 모델로 말을 걸어요. **유아**는 캐릭터이고 **EXAONE**은 답을 만드는 모델이에요. 이 퀘스트는 Ai-project의 원래 모델이나 독립 실행 디스코드의 기본 모델을 바꾸지 않아요.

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

1. 작업대에서 **개인 설정 저장**을 한 번 누르고 닫아요. 파일 탐색기 주소 칸에 `%LOCALAPPDATA%\NewAI`를 붙여 넣고 `workbench.json`을 찾으세요. macOS/Linux의 기본 위치는 `~/.config/newai/workbench.json`이에요.
2. `workbench.json`을 **다른 이름으로 복사**해 백업하고, 원본만 텍스트 편집기로 열어요. 아래는 **추가할 두 항목의 예시**이지 기존 파일 전체를 덮어쓰는 내용이 아니에요.

   ```json
   {
     "providers": {
       "ollama_local": {"type": "ollama", "url": "http://127.0.0.1:11434"}
     },
     "ua_model": {"provider": "ollama_local", "id": "exaone3.5:2.4b"}
   }
   ```

3. 기존 최상위 `{ … }` 안에 `providers`가 있으면 그 안에 `ollama_local`만 추가해요. 이미 같은 이름이 있으면 주소와 종류가 맞는지 확인해요. `ua_model`이 있으면 그 값만 바꾸고, 없으면 `providers`와 같은 깊이에 추가해요. 항목 사이는 쉼표, 마지막 항목 뒤에는 쉼표를 넣지 않아요. `agents`·Discord·방송 설정은 지우지 마세요. 다른 에이전트만 바꾸려면 `ua_model` 대신 기존 `agents`에서 그 사람의 항목에 `model`을 지정해요. [전체 형태 예시](../../../integrations/ai-project/providers.example.json).
4. **UTF-8(BOM 없음)**으로 저장하고 `NewAI.cmd`로 작업대를 다시 열어요. **에이전트 → 유아(U.A.) → 공통 처리 시작** 후, `블록 공방의 입구를 꾸미는 방법을 하나 추천해 주세요.`를 **선택한 에이전트에 시험 질문**으로 보내요. 외부 모델을 골랐을 때 작업대의 내장 모델 선택 상자는 그 연결을 덮어쓰지 않아요.

저장한 뒤, 작업대를 다시 열기 전에 JSON 문법을 확인하려면 새 PowerShell에서 아래 한 줄을 실행해요. 아무 출력 없이 끝나면 읽을 수 있는 형식이에요. 오류가 나면 따옴표와 쉼표부터 보세요.

```powershell
Get-Content -Raw -Encoding UTF8 "$env:LOCALAPPDATA\NewAI\workbench.json" | ConvertFrom-Json -ErrorAction Stop | Out-Null
```

## 3. 연결을 확인하기

시험 답만으로는 어떤 모델을 썼는지 알 수 없어요. **공통 처리를 켠 채로** `NewAI.cmd`가 들어 있는 폴더를 PowerShell에서 열고 다음을 한 줄씩 실행하세요. 작업대를 하나만 켰을 때의 예시예요.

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
- **돌아가기:** 작업대를 닫고 `ua_model`을 지우거나 백업으로 복구해요. 다시 열면 이전 내장 모델을 써요. 모델 파일이 없다면 **모델과 연결 도구 준비**를 다시 해요. 각 프로그램의 연결을 닫았다 다시 열어야 새 설정이 적용돼요.

## 보너스 · OpenAI 호환 모델을 같은 PC에서 연결

이미 **OpenAI 호환 채팅**을 제공하는 프로그램을 쓰고 있다면 아래처럼 등록할 수 있어요. 주소와 모델 ID는 프로그램이 보여 주는 값을 넣어요. 아래 둘은 **예시**예요. 단순히 주소를 적는다고 그 프로그램이나 모델이 설치되지는 않아요.

```json
{
  "providers": {
    "compatible_local": {"type": "openai-compatible", "url": "http://127.0.0.1:1234/v1"}
  },
  "ua_model": {"provider": "compatible_local", "id": "example-model"}
}
```

- 주소는 `/v1`이 포함된 **기본 주소**로 적고 `/chat/completions`나 `/models`를 끝에 붙이지 않아요. 제공자가 이 채팅 방식과 맞는지 먼저 확인해요.
- 모델 목록을 제공하지 않는 연결은 `catalog: manual`이 될 수 있어요. 목록이 별도 권한을 요구하지만 채팅은 되는 서버에서만 제공자 항목에 `"skip_catalog": true`를 추가하세요. 이때도 정확한 ID로 시험 질문을 보내야 확인돼요.

## 선택 · 다른 컴퓨터나 외부 제공자에 보낼 때

외부 주소는 기본으로 거부해요. 다른 PC나 외부 업체에 연결할 때만 **HTTPS와 `"allow_remote": true`**를 제공자 항목에서 함께 사용해요. 외부 제공자는 현재 문장, 캐릭터 지침, 해당 연결의 최근 문답 최대 3쌍을 받을 수 있어요. 방송은 앞 문답을 붙이지 않지만 시청자 질문, 마이크 **전사 텍스트**, 무입력 주제를 보낼 수 있어요. 원본 음성은 보내지 않아요. 동의와 제공자의 보관·이용 조건을 확인하지 못했다면 내장 모델 또는 같은 PC의 모델을 쓰세요. 같은 PC 제공자라도 별도 프로그램의 로그 설정은 확인해요.

키가 필요하면 제공자 항목에 `"key_env": "NEWAI_MODEL_KEY_LAB"`처럼 **이름만** 적어요. 값은 Windows의 **계정 환경 변수 편집**에서 그 이름의 사용자 변수로 저장하고, 변경을 읽도록 작업대를 완전히 닫았다 다시 열어요. 설정 파일, 주소, 채팅, 로그에 키 값을 넣지 말고 다른 서비스의 키를 재사용하지 마세요.

**검증 범위:** Ollama·OpenAI 호환 경로는 로컬 테스트 서버로 요청과 오류 처리를 확인했어요. 실제 EXAONE 설치와 외부 계정은 아직 검증하지 않았어요. [다음: CUDA](CUDA.md) · [Ai-project에서 사용](../Ai-project/NewAI-Integration.md) · [비공개 방송 리허설](Broadcast-Rehearsal.md)
