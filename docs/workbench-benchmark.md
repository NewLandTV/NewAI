# NewAI 음성 코어 · What / How / Why

## What

C++17로 **Canora의 24 kHz float32 모노 → 48 kHz 16비트 stereo PCM** 변환과 **VTube Studio용 25 ms RMS 음량**을 처리한다. Windows x64에서는 검토용 ZIP에 선택형 DLL을 넣고, 라이브러리가 없거나 ABI가 다르면 기존 NumPy 변환과 Python RMS를 쓴다. Discord(Node.js)와 방송 브리지는 음성 워커를 통해 같은 변환을 쓴다. Whisper의 다운샘플링·디코딩과 Canora 추론은 바꾸지 않았다.

## How

- Linux x86-64 / Intel Xeon 2.60 GHz, 사용 가능 논리 CPU 2개; GCC 12.2 `-O3 -ffp-contract=off`; Python 3.11.2 / NumPy 2.2.6 / Node 24.21.0. BLAS·OpenMP 스레드 수는 1. Windows는 호환성만 검사하며 이 표의 속도는 Windows의 수치가 아니다.
- 공개용 결정적 합성 입력(0.02초·2초·10초), 입력 크기마다 12회 예열과 40회 측정. Python↔C++는 실행 순서를 반복별로 뒤집어 측정했다. 비교용 Node는 별도 상주 프로세스에서 같은 작업을 수행했다. 기동은 7회씩 별도로 측정한다. 수치는 한 환경에서 얻은 관측값이며 신뢰구간이 아니다.
- 세 구현의 stereo 출력 SHA-256이 일치했고 RMS 절대 오차 허용치는 `1e-12`였다. RMS는 리스트로 꺼내는 비용을, stereo는 최종 바이트 생성 비용을 포함한다. JSONL은 파형·PCM 양방향 Base64를 담는 **별도 연결 비용 모형**이다. 기존 Node 앱에서는 음성 워커에 텍스트 또는 수신 PCM을 넘기므로 이 모형을 운영 경로의 종단 측정으로 해석하면 안 된다.

### 2초 입력 · 중앙값 / p95 (ms), 중앙값 지연 감소율

| 작업 | 기존 Python·NumPy | C++ 포함 호출 | 비교용 Node | C++ vs 기존 | C++ vs 비교용 Node |
|---|---:|---:|---:|---:|---:|
| PCM stereo 변환 | 0.639 / 0.796 | 0.224 / 0.270 | 3.791 / 5.608 | 65.0% | 94.1% |
| RMS 창 계산 | 7.449 / 11.115 | 0.264 / 0.327 | 0.373 / 0.434 | 96.5% | 29.3% |
| PCM 왕복 JSONL 모형 | 6.524 / 9.960 | 5.925 / 9.472 | — | 9.2% | — |

감소율은 `(기준 중앙값 − C++ 중앙값) / 기준 중앙값`이다. 10초 JSONL 왕복의 중앙값은 36.670 → 36.056 ms(1.7%)였다. 0.02초 왕복의 p95는 **0.230 → 0.255 ms(약 11% 증가)**였다. 같은 양의 입출력과 캐시 응답만 처리하는 대조군은 2초 입력에서 3.253 ms였다. 이는 연결 비용의 규모를 보여 줄 뿐 인코딩·스케줄링 시간을 정확하게 분해하지 않는다.

Python 워커 기동 중앙값은 84.63 ms, C++를 올린 워커는 89.13 ms, Node 비교 프로세스는 36.15 ms였다. 상주 Python의 DLL/공유 라이브러리 첫 로드 한 번은 0.32 ms였다. 10초 왕복 뒤 워커 피크 RSS는 Python 55.3 MiB, C++ 55.8 MiB, Node 비교 프로세스 130.3 MiB였으며, 각 값에는 다른 런타임·타이밍·입출력 버퍼가 포함된다. C++가 앱 전체 메모리를 절약한다는 근거로 쓰지 않는다.

### 재현

```sh
cmake -S native -B native/build -DCMAKE_BUILD_TYPE=Release
cmake --build native/build --config Release
python test/native_pcm_test.py
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python scripts/benchmark-pcm.py --repeats 40
```

Python 환경에 NumPy와 Node.js 24가 필요하다. Windows에서는 x64 Visual Studio 도구로 `cmake -S native -B native/build -A x64`를 사용하고 `--config Release`로 빌드한다. [반복별 원본, 크기별 p95·RSS, 출력 해시](benchmarks/pcm-linux-x64.json)

## Why · 해석과 한계

- RMS의 큰 차이는 Python 샘플 순회와 청크 슬라이싱을 한 번의 C++ 호출로 바꾼 결과다. 이미 벡터화된 NumPy stereo는 절대 차이가 작고, Node는 `Buffer`를 이용한 동일 계산의 **비교용 코드**다. 더 최적화된 Node TypedArray나 NumPy 벡터 RMS의 상한을 말해 주지 않는다.
- 작업대는 같은 프리셋의 가중치를 공유하되 메모리 중복을 피하려고 GGUF 하나만 적재한다. 다른 프리셋 요청은 기존 모델을 내리고 새 모델을 올리므로 반복 전환이나 동시 요청에는 대기가 늘 수 있다. 대화는 연결별 최근 3쌍/15분이며 모델의 생성 문맥은 매 요청 후 비운다. 모델/음성별 짧은 대기열을 두고 초과 요청은 바로 다시 시도할 수 있도록 거절한다. 외부 서버, 파일로 저장되는 대화, 멀티 사용자 계정은 제공하지 않는다.
- 전부 C++로 옮기거나 Node 네이티브 애드온을 별도로 배포하는 대신 Python 음성 경계를 유지했다. 재빌드·플랫폼 호환성 부담을 줄이는 대신 요청을 직렬화하고 PCM을 복사·직렬화하는 비용은 남는다. 전체 LLM·음성 응답이 위 표만큼 빨라졌거나 재생 지연이 개선됐다고 주장하지 않는다.
- Linux에서 실제 Qwen3 로컬 답변(Discord 점검·설치된 Ai-project 제공자), Canora → Whisper 왕복 및 방송 공유 TTS를 시험했다. 자동 검사에 모델 적재 공유 및 문맥 분리, 재시작 후 이전 문맥 차단, Windows 빌드·DLL 일치·패키지 실행을 포함했다. OBS/VTube Studio 실기기와 Discord 라이브 채널, 실제 Python 미설치 Windows의 대화상자/WinGet 설치 성공률은 검증 범위 밖이다.

## 공식 참고 자료

- [CPython 3.11 Windows 설치](https://docs.python.org/3.11/using/windows.html#the-full-installer), [Microsoft WinGet install 옵션](https://learn.microsoft.com/windows/package-manager/winget/install), [Node.js 공식 배포본 SHA-256](https://nodejs.org/dist/v24.22.3/SHASUMS256.txt)
- [CPython 3.11 ctypes](https://docs.python.org/3.11/library/ctypes.html), [NumPy 2.2 repeat](https://numpy.org/doc/2.2/reference/generated/numpy.repeat.html), [Node 24 Buffer](https://nodejs.org/docs/latest-v24.x/api/buffer.html)
- [프리셋·모델 파일](../model/ua-presets.json), [기존 음성·방송 비교와 모델 원본 출처](ua-v13-report.md)
