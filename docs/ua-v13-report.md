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

- **재생:** 같은 Canora `seoyeon` int8, 같은 문장 분할과 48 kHz PCM, 같은 `ffplay` 가상 장치에서 비교했어요. 기준 `e90a6f6`의 순차 스케줄은 청크를 합성·전달한 뒤 다음 합성을 시작해요(2스레드 1개). 개선 스케줄은 워커 2개에 각각 1스레드를 주고 두 번째 합성을 동시에 시작해요. 두 방식 모두 미리 준비하고, 네 문장을 각 세 번 배치 순서를 번갈아 실행했어요.
- **처음/공백/전체:** 승인부터 `ffplay` 재생 시계가 첫 발성 구간(25 ms RMS 블록)에 처음 닿기까지, 첫 청크의 마지막 발성에서 두 번째 첫 발성까지의 간격 추정, 그리고 재생기가 정상 종료되기까지예요. 공백은 합성물 자체의 앞뒤 무음과 양쪽 청크에서 관측한 가상 재생 시계의 시간차로 구분했어요. 수십 ms 변동은 측정 한계에 가까워요. 실제 스피커 출력, OBS 방송 지연, Live2D 모션 지연은 이 시험에 들어가지 않아요.
- **인식:** `seoyeon`이 말한 고정 한국어 문장 여섯 개를 깨끗한 원음과 +10 dB SNR 백색잡음으로 준비했어요. 같은 48 kHz 스테레오 바이트를 두 모델에 각각 세 번 넣었어요. CPU 2스레드·int8·한국어·beam 1·앱과 같은 VAD를 썼고, 준비 뒤 인식 완료 시간과 문자 오류율(CER)을 쟀어요. CER은 NFC에서 공백과 구두점을 제외하고 편집 횟수를 전체 참조 글자 수로 나눈 값이에요. 사람·사투리·마이크·실제 디스코드 수신의 정확도를 나타내지 않아요.
