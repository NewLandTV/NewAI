# NewAI v1.3.0-dev · 디스코드 음성과 방송 자막 검수

[Windows 설치·장비 점검](install-v1.3-dev.md) · [측정 코드](../model/evaluate_voice_v13.py)

## 디스코드

- `v1.2.0-dev` 계열에서 역할 표시와 사고 모드 토큰만 남은 입력을 넘기면 정리 후 빈 입력이 되어 **로컬 추론에 실패했어요**가 재현됐어요. 이제 그 입력은 추론 없이 다시 물어보도록 돌려보내요. 사용자가 실제 서버에서 본 메시지가 같은 원인이었는지는 확인하지 못했어요.
- 모델 파일·시작·생성 오류와 음성 파일·도구·준비 오류를 구분했어요. 봇이 접속하면 음성 모델을 별도로 준비하고, 실패한 뒤에도 멘션 텍스트는 남아요. 음성 채널 권한·입장 실패·DAVE 거절·인식·합성·재생 단계는 다른 상태로 표시해요. [Discord 음성 연결 안내](https://docs.discord.com/developers/topics/voice-connections)와 [닫힘 코드 4017 안내](https://docs.discord.com/developers/topics/opcodes-and-status-codes#voice-voice-close-event-codes)를 참고했어요. 모의 채널에서는 DAVE 거절, 재시도, 연결 중 취소와 늦게 들어온 인식 결과 폐기를 확인했어요.
- 음성 채널 권한, UDP와 DAVE 협상, 실시간 수신과 채널에 실제로 들리는 소리는 서버에서 별도 확인이 필요해요. 로컬 음성 시험이 성공해도 서버나 마이크 시험을 대신하지 않아요.

## 비교 출처 · 공개 평가

### Whisper · 음성 인식

| 모델 | 파라미터 | OpenAI 논문 Fleurs 한국어 (표 13, WER 표기) |
| --- | ---: | ---: |
| tiny | 39M | 36.1% |
| base | 74M | 27.8% |

출처: [OpenAI, Robust Speech Recognition via Large-Scale Weak Supervision, 표 1·13](https://arxiv.org/html/2212.04356#A4.T13). OpenAI [공식 README](https://github.com/openai/whisper#available-models-and-languages)의 영어·A100 상대 속도는 tiny 약 10배, base 약 7배(large 기준)예요. 아래의 한국어·CPU·int8 시험 지연과 같은 수치가 아니에요. NewAI에서 시험한 가중치는 Systran의 멀티링구얼 CTranslate2 변환 [base](https://huggingface.co/Systran/faster-whisper-base/tree/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66)와 [tiny](https://huggingface.co/Systran/faster-whisper-tiny/tree/d90ca5fe260221311c53c58e660288d3deb8d356)예요.

### Canora · 한국어 합성

| EmpirioLabs 공개 비교 | CER ↓ | UTMOS ↑ |
| --- | ---: | ---: |
| Canora `seoyeon` | 3.34% | 4.23 |
| Canora `minjun` | 3.32% | 3.96 |
| MeloTTS Korean | 3.41% | 3.82 |
| Piper `ko_KR-kss-medium` | 4.51% | 3.60 |

[EmpirioLabs Canora 모델 카드·Results](https://huggingface.co/empiriolabsai/canora-korean/blob/ad11531a683672b83385582ac4321a30ebb4d182/README.md): 2026-11-20, 학습에 쓰지 않은 한국어 문장 200개를 각 시스템에 똑같이 읽힌 뒤 Whisper large-v3 전사로 CER을 계산했어요. UTMOS는 자연스러움 자동 추정값(1~5)이지 사람 청취 평가가 아니에요. 위 표와 별도로, NewAI가 쓰는 **ONNX int8 `seoyeon`은 CER 3.48%·UTMOS 3.49**로 보고돼요. 배포자는 60문장·AMD EPYC 7B13·4스레드에서 ONNX int8이 합성 계산 시간 대비 오디오 길이 5.2배였다고 보고했어요. OBS로 첫 소리가 나는 시간과는 다른 측정이에요. NewAI는 같은 Canora 모델을 유지했고 다른 합성 모델을 직접 듣거나 평가하지 않았어요.

## NewAI에서 직접 측정한 조건

- **재생:** 같은 Canora `seoyeon` int8, 같은 문장 분할과 48 kHz PCM, 같은 `ffplay` 가상 장치에서 비교했어요. 기준 `e90a6f6`의 순차 스케줄은 청크를 합성·전달한 뒤 다음 합성을 시작해요(2스레드 1개). 개선 스케줄은 워커 2개에 각각 1스레드를 주고 두 번째 합성을 동시에 시작해요. 두 방식 모두 미리 준비하고, 세 문장을 각 두 번 배치 순서를 번갈아 실행했어요.
- **처음/공백/전체:** 승인부터 `ffplay` 재생 시계가 첫 발성 구간(25 ms RMS 블록)에 처음 닿기까지, 첫 청크의 마지막 발성에서 두 번째 첫 발성까지의 간격 추정, 그리고 재생기가 정상 종료되기까지예요. 공백은 합성물 자체의 앞뒤 무음과 양쪽 청크에서 관측한 가상 재생 시계의 시간차로 구분했어요. 수십 ms 변동은 측정 한계에 가까워요. 실제 스피커 출력, OBS 방송 지연, Live2D 모션 지연은 이 시험에 들어가지 않아요.
- **인식:** `seoyeon`이 말한 고정 한국어 문장 여섯 개를 깨끗한 원음과 +10 dB SNR 백색잡음으로 준비했어요. 같은 48 kHz 스테레오 바이트를 두 모델에 각각 세 번 넣었어요. CPU 2스레드·int8·한국어·beam 1·앱과 같은 VAD를 썼고, 준비 뒤 인식 완료 시간과 문자 오류율(CER)을 쟀어요. CER은 NFC에서 공백과 구두점을 제외하고 편집 횟수를 전체 참조 글자 수로 나눈 값이에요. 사람·사투리·마이크·실제 디스코드 수신의 정확도를 나타내지 않아요.

원래 네 문장 × 세 번을 인식 평가와 한 번에 실행할 때 제한 시간을 넘겨 완전한 결과가 남지 않았어요. 재실행에서는 기존 문장 두 개와 길이 차가 큰 문장 한 개에서 각 두 번 재생했고, 인식 시험은 별도로 진행했어요. `python model/fetch_runtime.py voice`로 정해진 Canora/base를 준비하고, 위 tiny 저장소의 `config.json`, `tokenizer.json`, `vocabulary.txt`, `model.bin`을 별도 폴더에 저장하면 재현할 수 있어요.

```sh
python model/evaluate_voice_v13.py --section playback --repeats 2 --samples 1 2 4
python model/evaluate_voice_v13.py --section asr --repeats 3 --asr-tiny <tiny-모델-폴더>
```

## NewAI에서 직접 측정한 결과

Linux · Intel Xeon 2.60 GHz 논리 CPU 2개 · Python 3.11.2 · ffplay 5.1.9 · ONNX Runtime 1.23.2 · faster-whisper 1.2.1 · CTranslate2 4.9.1. [재생 문장과 반복별 측정값](ua-eval/v1.3/playback.json) · [인식 원문·전사·반복별 측정값](ua-eval/v1.3/asr.json).

### 방송 음성 재생 · 초, 각 방식 6회 중앙값

| 방식 | 승인 → 첫 발성 | 청크 사이 공백 | 승인 → 재생 종료 |
| --- | ---: | ---: | ---: |
| 기존 순차 | 3.96 | 7.75 | 19.46 |
| 선행 합성 | 5.49 | 2.50 | 15.92 |
| 변화 | **1.53초 느림** | **5.25초 감소** | **3.54초 감소** |

| 문장 시작 / 청크 글자 수 | 첫 발성 기존 → 개선 | 공백 기존 → 개선 | 전체 기존 → 개선 |
| --- | ---: | ---: | ---: |
| 안녕하세요, 유아예요. / 12·22 | 3.96 → 5.49 | 4.29 → 0.58 | 13.46 → 11.25 |
| 방송이 많이 떨렸겠어요. / 13·41 | 4.07 → 5.78 | 7.75 → 2.50 | 19.46 → 15.92 |
| 네, 같이 해봐요. / 10·51 | 3.47 → 4.95 | 9.94 → 6.55 | 21.77 → 19.89 |

이 CPU에서는 **첫 소리가 더 빠르지 않았어요.** 두 번째 청크를 기다리는 공백과 전체 재생은 줄었지만, 길이 차가 큰 답에는 여전히 긴 공백이 있었어요. 합성물 청크 자체에 들어 있는 무음의 중앙값은 두 방식 모두 0.58초였어요. 작업 시작 전 음성 엔진 준비 시간의 단일 관측값은 3.53초 → 7.02초였고, 개선 방식에는 같은 모델의 두 번째 복사본을 올리는 비용도 있어요. 두 번째 워커를 열지 못하면 순차 합성으로 돌아가요.

### 한국어 음성 인식 · 조건별 모델당 18회

| 모델 | 깨끗한 합성음 인식 중앙값 / CER | 백색잡음 +10 dB SNR 인식 중앙값 / CER |
| --- | ---: | ---: |
| Whisper base | 1.257초 / 9.62% (30/312) | 1.241초 / 19.23% (60/312) |
| Whisper tiny | 0.615초 / 6.73% (21/312) | 0.621초 / 32.37% (101/312) |

입력 길이는 2.83–4.25초였어요. `tiny`는 이 시험에서 대략 두 배 빠르고 깨끗한 여섯 문장의 CER도 낮았지만, 잡음 조건에서 오류가 더 많았어요. 정규화는 `일곱`과 `7` 같은 표기를 같게 취급하지 않으므로 CER과 의미 정확도는 달라요. 표본이 작고 합성 음성 한 종류뿐이라 **배포판의 Discord 음성 인식은 base를 유지해요.**

## 검수 범위

- 로컬 Node 검사 16개(실제 모델의 **합성 → Opus → 인식 → 문맥 생성 → 재합성**)와 Python 오프라인 검사 40개를 통과했어요. 승인·자동 차단·재생 중단, 지연된 두 번째 자막, 타이밍 정보가 앞서지 않는지, VTube Studio 신호 수락·복구를 대체 연결로 확인했어요.
- 작업대의 일반 창과 좁은 창, ZIP 무결성·SHA-256·Windows 실행 파일 줄바꿈, 추출한 작업대의 오프라인 시작을 확인했어요. [GitHub Windows 검사](https://github.com/NewLandTV/NewAI/actions/runs/46244884992)에서도 추출한 ZIP의 `NewAI.cmd --smoke`와 작업대 검사를 실행해 통과했어요. 개인 Windows PC의 첫 모델 다운로드, 음성 장치나 방송 연결을 보장하지 않아요.
- 이 버전으로 실제 Discord 음성, OBS 송출, Live2D를 연결하지 않았어요. 이전 버전에서 확인한 연결 설정은 유지했으며 새 버전 실기기 결과는 [장비 점검표](install-v1.3-dev.md)대로 별도로 확인해 주세요.

## 후속 수정 · 디스코드 로컬 음성 인식

- 기존 코드는 Canora가 만든 PCM을 메모리의 WAV로 감싼 뒤 faster-whisper에 넘겼어요. Linux에서 Python 3.12 / PyAV 19.0.2로 실행하니 합성은 됐지만 음성 인식에서 `TypeError: open() got an unexpected keyword argument 'metadata_errors'`가 발생했어요. [PyAV 19 변경 기록](https://github.com/PyAV-Org/PyAV/blob/v19.0.2/CHANGELOG.rst#v1900)에 해당 인자와 Python 3.11 지원이 제거됐다고 나와요. Python 3.11 / PyAV 18.1.1에서는 기존 시험도 통과했으므로 사용자 PC의 원인이 같다고 단정할 수 없어요.
- 이제 합성 음성과 디스코드에서 복원한 음성 모두 바로 16 kHz 단일 채널 배열로 바꿔 Whisper에 넣어요. 설치는 PyAV 18.1.1로 고정했고 방송 합성에는 손대지 않았어요. 수정 뒤 두 조합에서 로컬 시험과 합성 한국어 세 문장의 인식을 확인했고, PyAV 19.0.2로 합성 → Opus → 인식 → 문맥 답변 → 재합성도 통과했어요.
- Windows 자동 검사에는 봇이나 마이크 없이 실제 Canora와 Whisper로 로컬 시험을 실행하는 항목을 추가했어요. 개인 PC의 마이크와 실제 채널 연결은 별도로 시험해 주세요.

## 후속 수정 · OBS 자막이 답변 끝에만 표시되는 문제

- `ffplay`에서 재생 시계가 들어오지 않도록 한 가상 재생에서 기존 코드는 재생이 끝난 뒤 답변 전체를 한 번만 보냈어요. 수정 뒤 같은 2초 음성에서는 첫 부분 자막이 약 0.28초에 나오고 재생 중에 글자가 늘어났어요. 정상 시계가 들어오는 재생에서도 점진 표시를 확인했어요. 이는 가상 장치와 모의 OBS 확인이며 실제 방송 지연 측정이 아니에요.
- 재생 시계의 첫 기록을 기다리는 동안에도 재생기에 넘긴 범위에서 자막 시간을 추정할 수 있어요. 실제 시계가 들어오면 그 시계를 사용하고, 입 움직임은 실제 시계에만 반응해요. 나중 청크를 아직 보내지 않았거나 재생을 중지했으면 그 뒤 자막은 내보내지 않아요. 승인·자동 검사, OBS 소스 이름, 디스코드 기능은 그대로예요.
