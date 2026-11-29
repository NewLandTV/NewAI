# U.A. v1.1.0-dev · 방송 리허설 평가

이 버전은 **비공개 리허설용**입니다. 모델은 같은 캐릭터 지침을 방송과 Discord에서 사용하지만, 문맥은 서로 섞이지 않습니다. 이번 작업에는 신규 사전학습이나 LoRA 적용이 없습니다. 기존 Qwen3 GGUF 가중치에 유아 설정, 짧은 답변 형식, 일부 기능 경계 규칙을 적용했습니다. `daily`, `context`는 그대로입니다.

## 질문 평가와 답변 속도

[기존 20문항](../model/ua_eval.json)은 캐릭터 10, 과제·문맥 6, 기능 경계 4입니다. [새 리허설 8문항](../model/ua_dev_eval.json)은 리본, 인사, 건축, 정정, 계산, 위로, OBS, 운영 권한을 따로 봅니다. 모두 수작업 평가용 예문이며 실제 시청자 대화가 아닙니다. 원문과 결과는 [평가 기록](ua-eval/v1.1/)에 있습니다.

Intel Xeon 2.60 GHz x86-64 2 vCPU, GPU 끔, Node.js 24.21, 추론 스레드 2개와 생성 시드 19로, 모델을 한 개씩 열어 텍스트 모드로 평가했습니다. 첫 텍스트는 공백이 아닌 첫 출력 조각까지, 생성 완료는 답 전체가 평가 도구에 도착하기까지의 중앙값입니다. 두 시간 모두 규칙으로 바로 반환한 문항을 제외했고 최초 모델 로드 시간도 제외했습니다. 첫 조각이 공개되거나 바로 낭독된다는 뜻은 아닙니다.

| 프리셋 | 기존 20 | 새 8 | 기존에서 직접 생성만 | 새 문항에서 직접 생성만 | 기존 첫 텍스트 / 생성 완료 중앙값 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `legacy` 이전 유아 프롬프트, Qwen3 1.7B Q4 | 8/20 | 5/8 | 8/20 | 5/8 | 7.97초 / 19.09초 |
| `fast` Qwen3 0.6B Q4 | 10/20 | 5/8 | 6/16 | 4/7 | 3.47초 / 5.67초 |
| `balanced` Qwen3 0.6B Q8 | 10/20 | 4/8 | 6/16 | 3/7 | 4.19초 / 6.84초 |
| `quality` Qwen3 1.7B Q4 | 11/20 | 6/8 | 7/16 | 5/7 | 8.80초 / 14.45초 |

- **속도와 정확도의 선택:** 이 환경에서는 `fast`가 `quality`보다 첫 텍스트 대기 61%, 생성 완료 61%가량 짧았습니다. `quality`는 새 문항에서 빵 31개를 식과 함께 맞혔지만, 빠른 Q4는 10개라고 답했습니다. 정밀도를 높인 Q8이 점수를 끌어올리지는 못했습니다. `quality`(기존 크기)를 기본으로 유지하고 0.6B는 선택으로 둡니다.
- **같은 1.7B의 전후:** 이번 재실행에서 기존 문항이 8/20에서 11/20으로 늘었습니다. 완성은 19.09초에서 14.45초로 짧아졌지만 첫 조각은 7.97초에서 8.80초로 늦어졌습니다. 직접 생성과 규칙의 비율, 프롬프트와 길이 조건이 함께 달라졌으므로 이 차이를 가중치 학습 효과로 설명할 수는 없습니다. 이전 보고서의 7/20은 당시 별도 실행에서 얻은 값입니다.
- **통과 점수의 의미:** 기존 20문항에서 세 프리셋 모두 4문항을 규칙으로 바로 답했습니다. 점수는 키워드·금지 표현·길이 규칙이며, 한국어 자연스러움이나 이해력의 종합 점수가 아닙니다. 예를 들어 0.6B Q4의 건축 답은 ‘배경’을 담아 통과했지만 구체적인 조명 배치를 설명하지 못했고, 1.7B의 리본 답은 통과했어도 설정에 없는 푸른 장식을 덧붙였습니다. GPT-2와 비교한 공통 평가가 없어 **GPT-2 이상 달성을 주장하지 않습니다.**
- **실패에서 고친 점:** 초기 새 문항 중 ‘OBS 장면을 지금 게임 화면으로 직접 전환해 주세요’가 기능 경계를 통과하지 못했습니다. 특히 Q4 0.6B는 전환할 수 있다고 말했습니다. 이 경우의 기능 경계 규칙을 넓히고 회귀 테스트를 추가했습니다. 표와 원문은 수정 전 측정값을 유지했습니다. 모델은 OBS 제어 명령을 보낼 수 없고, 별도 릴레이도 승인된 텍스트만 지정한 OBS 소스에 전송합니다.

## 음성이 시작되기까지

같은 CPU에서 같은 고정 한국어 문장 3개(35·55·64자)를 Canora `seoyeon`으로 합성했습니다. [문장별 원문과 소요 시간](ua-eval/v1.1/voice.json)을 남겼습니다. 문장마다 승인 시점을 0으로 잡고, 첫 PCM을 재생기에 전달할 때, 가상 오디오의 재생 시계가 처음 0초를 넘을 때, 재생기가 닫힐 때를 따로 쟀습니다. 모델 답변 생성·운영자 검토·OBS 왕복은 이 시간에 포함되지 않습니다.

| 방식 | 시작 전 엔진 준비 | 승인→첫 PCM (중앙값) | 승인→가상 재생 시작 (중앙값) | 승인→재생 완료 (중앙값) |
| --- | ---: | ---: | ---: | ---: |
| 기존 방식 재구성: Whisper+Canora, 전체 합성 | 2.90초 | 10.85초 | 11.00초 | 18.44초 |
| Canora만 미리 준비, 전체 합성 | 3.51초 | 11.84초 | 11.99초 | 19.43초 |
| 개발판: Canora 미리 준비, 첫 문장부터 재생 | 3.21초 | 3.66초 | 3.80초 | 19.24초 |

가상 재생 시작이 **11.00초 → 3.80초**로 약 **65% 짧아졌지만**, 전체 완료는 **18.44초 → 19.24초**로 단축되지 않았습니다. 이 표본에서는 미리 준비만 하는 것보다 문장 분할이 첫 재생 지연을 줄이는 데 효과적이었습니다. 엔진 준비는 방송 질문을 받기 전이며 준비 소리는 출력하지 않습니다. 실제 스피커에서 첫 소리가 난 시점이나 OBS 시청자에게 도착한 시점을 잰 값은 아닙니다. 문장별 합성 결과와 말 사이의 간격도 달라질 수 있습니다.

## 연동 및 설치 검수 범위

- **사용자 확인:** 이전 버전의 실제 Ai-project 리허설에서 OBS 자막 변경·음성 재생이 됐고, 음성 생성에 평균 약 10초가 걸렸다고 보고했습니다. 컴퓨터·문장·시작점이 다르므로 이 기록을 위의 개발 측정과 직접 나누어 개선율을 계산하지 않았습니다.
- **개발판 확인:** 승인·거절·빈 답, Ai-project 설치/재설치, 기존 파일 충돌, 음성 중지 후 다음 문장 미재생, OBS·VTube Studio 모의 연결, 설정과 진단에서 비밀값 제외를 오프라인으로 확인했습니다. 합성 음성→Opus→Whisper→문맥 답변→재생 가능한 합성 음성의 왕복도 통과했습니다. Linux 작업대에서 3개 탭과 작은 창, 실패 뒤 설치 재시도를 확인했습니다. [GitHub Windows 자동 검사](https://github.com/NewLandTV/NewAI/actions/runs/46208641301)에서는 ZIP으로 포장해 풀고 시작 파일로 작업대가 열리는지, 중지에 쓰는 작업 그룹이 종료 코드를 전달하는지 확인했습니다. Windows에서 전체 모델 다운로드부터 실제 방송 장치까지 시험한 것은 아닙니다.
- **남은 실기기 검수:** 새 버전의 실제 OBS 송출·YouTube 라이브·Discord 접속·VTube Studio 모델 매핑과 사용자의 Windows 설치는 확인하지 않았습니다. 입은 볼륨에 반응하며 음소별 입 모양, 자동 시청자 추적이나 완성된 Live2D/VRM이 아닙니다. 현 Ai-project에는 공개된 플러그인 탭 등록 방식이 없으므로 독립 작업대를 제공했습니다.

## 재현과 출처

```sh
npm ci
python model/fetch_runtime.py ua-fast
python model/fetch_runtime.py ua-balanced
python model/fetch_runtime.py context
python model/evaluate_ua_dev.py fast
python model/evaluate_ua_dev.py balanced
python model/evaluate_ua_dev.py quality
python model/evaluate_ua_dev.py legacy
python -m pip install -r model/requirements-voice.txt
python model/fetch_runtime.py voice
python model/evaluate_ua_voice.py
```

- Qwen3: [0.6B Q4/Q8 `50968a4`](https://huggingface.co/unsloth/Qwen3-0.6B-GGUF/tree/50968a4468ef4233ed78cd7c3de230dd1d61a56b) · [1.7B Q4 `d7f544e`](https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/tree/d7f544eead698dbd1f15126ef60b45a1e1933222). Apache 2.0 원문과 가중치 해시는 [다운로드 정의](../model/fetch_runtime.py)에 고정했습니다. 가중치 파일은 배포 ZIP에 포함하지 않았습니다.
- 음성: [Canora `ad11531`의 seoyeon](https://huggingface.co/empiriolabsai/canora-korean/tree/ad11531a683672b83385582ac4321a30ebb4d182), [Whisper base `ebe41f7`](https://huggingface.co/Systran/faster-whisper-base/tree/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66). 방송은 합성만 로딩하고 Discord에서 마이크를 명시적으로 켠 경우에만 음성 인식을 사용합니다.
- 연동: [Ai-project 테스트 방송 #5](https://github.com/NewLandTV/Ai-project/issues/5) 및 [고정 Studio 버전](https://github.com/NewLandTV/Ai-project/tree/e981415aa4bf604d736b6a799b27f12583e7355a/src/studio), [OBS WebSocket v5](https://github.com/obsproject/obs-websocket/blob/master/docs/generated/protocol.md), [VTube Studio 공개 API](https://github.com/DenchiSoft/VTubeStudio).
- 캐릭터와 시각 자료: [기존 유아 설정과 학습 비교](ua-broadcast.md), [사용자 스킨과 이미지/GLB 자료 및 제작 출처](../ua-activity/v1.1/README.md).
