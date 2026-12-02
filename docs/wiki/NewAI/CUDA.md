# 선택 퀘스트 · NVIDIA CUDA로 내장 모델 실행하기

[NewAI 홈](Home.md) · [이전: 모델 교체](Model-Providers.md) · [막혔을 때](Troubleshooting.md#cuda)

**목표:** 같은 내장 모델의 CPU 답과 CUDA 답을 각각 받아 보고, NewAI가 실제로 GPU에 모델 층을 옮겼는지 확인해요. CUDA는 선택이에요. NVIDIA가 없거나, 내장 CPU에서 답이 오지 않는다면 먼저 [첫 대화](Quick-Start.md)부터 확인하세요. Ollama가 쓸 GPU는 Ollama 쪽에서 관리하므로 이 설정을 적용하지 않아요. Ollama 모델이 실행 중일 때 `ollama ps`로 장치 표시를 확인할 수 있어요.

## 1. PC와 사용 도구 확인

1. 이 안내는 **NVIDIA GPU가 있는 Windows x64** 기준이에요. `node-llama-cpp`는 Windows와 Linux용 CUDA 바이너리를 제공해요. macOS 및 NVIDIA가 없는 PC는 이 경로를 사용하지 않아요.
2. PowerShell에서 `nvidia-smi`를 실행해 GPU 모델명과 드라이버가 보이는지 확인해요. 장치가 없다고 나오거나 명령이 작동하지 않으면 [NVIDIA 공식 드라이버](https://www.nvidia.com/en-us/drivers/)부터 확인하세요. `nvidia-smi`에 표시되는 CUDA 버전은 드라이버가 지원하는 버전이지 Toolkit이 설치됐다는 증거가 아니에요.
3. [node-llama-cpp CUDA 공식 가이드](https://node-llama-cpp.withcat.ai/guide/CUDA)에 따라 GPU·드라이버에 맞는 [CUDA Toolkit](https://developer.nvidia.com/cuda-downloads)을 준비하고, 설치 뒤 안내에 따라 재시작해요. 이 검토판의 `node-llama-cpp 3.22.4` 가이드는 Toolkit **13.1 이상**을 권장하고, 제공 바이너리는 **12.4 및 13.1**로 빌드됐다고 설명해요. 이미 호환되는 CUDA 12.4 이상(12.x)이 있다면, 재설치 전에 다음 점검부터 해 보세요. `nvcc --version`은 Toolkit 도구가 실행 경로에 잡혔을 때 버전을 확인할 수 있어요.
4. **실행 준비 → 모델과 연결 도구 준비**를 마쳤는지 확인하고, Node.js 24와 npm이 보이는 PowerShell에서 NewAI 폴더를 열어 실행해요.

   ```powershell
   node --version
   npx --no node-llama-cpp inspect gpu
   ```

   **확인:** `CUDA: available`과 NVIDIA 장치, 사용/여유 VRAM이 보여야 해요. 이 결과는 라이브러리 점검이에요. 아직 NewAI 모델이 GPU를 사용한다는 뜻은 아니에요. `npx`를 찾을 수 없다면 작업대가 받은 Node는 PowerShell 경로에 없을 수 있어요. 같은 Node 24의 npm/`npx.cmd`를 사용해 검사하거나 공식 Node 24 설치에서 npm을 포함하세요.

## 2. 내장 fast를 CUDA로 지정

1. 처음은 비교적 작은 **`fast`** 모델을 권장해요. **모델 연결 → 내장 Qwen**에서 모델과 **CPU**를 선택하고, **내장 모델 열기 시험**과 **고정 질문으로 답변 시험**을 눌러요. 선택한 모델이 아직 없다면 SMD에서 그 모델을 고른 뒤 모델 준비를 하세요.
2. 같은 모델의 실행 장치를 **CUDA**로 바꿔 두 시험을 반복해요. **요청 CUDA / 실제 CUDA**를 각각 확인하세요. CPU로 복귀했다면 CUDA 성공이 아니에요. 같은 장치를 계속 쓰려면 SMD 장면 구성이나 에이전트에 따로 선택해 저장하세요.
3. 파일에서 지정할 때는 [설정 백업 방법](Model-Providers.md#설정-파일을-직접-편집하고-싶다면)대로 복사한 뒤 다음 값을 `workbench.json`의 `ua_model`에 넣어요. 다른 에이전트라면 그 사람의 `model`에 넣어요.

   ```json
   {"provider": "builtin", "id": "fast", "device": "cuda", "cpu_fallback": false}
   ```

   에이전트 설정을 바꿨다면 공통 처리를 다시 열고 [연결 확인](Model-Providers.md#3-연결을-확인하기)의 `provider ua` 점검을 실행할 수 있어요. 아래는 **성공 판정**이지 이 개발 변경에서 얻은 NVIDIA 측정값이 아니에요.

   | 항목 | CUDA로 실행됐을 때 |
   | --- | --- |
   | `provider` / `model` | `builtin` / `fast` |
   | `requested` / `device` | `cuda` / `cuda` |
   | `gpu_layers` | **0보다 큰 수** |
   | `fallback` | `null` |

**완료 조건:** 위 네 항목이 맞고 시험 질문의 답이 와요. `nvidia-smi`에 프로그램이 보이는 것만으로는 성공이 아니에요. 속도를 비교하려면 같은 PC·같은 모델로 [CPU/CUDA 재현 절차](../../v1.5-report.md#nvidia-장비에서-비교-재현)를 따라 비교해요.

## 3. 실패를 분리하고 원래대로 돌아가기

| 상태 | 다음 확인 |
| --- | --- |
| `CUDA_INIT` · 초기화 실패 | 드라이버, 재부팅, `inspect gpu`, Node 및 라이브러리 위치를 확인해요. GPU 종류 불일치가 나오면 [공식 가이드의 오류 대응](https://node-llama-cpp.withcat.ai/guide/CUDA#fix-cuda-gpu-type-mismatch)을 봐요. |
| `CUDA_MEMORY` · 메모리 할당 실패 | GPU를 쓰는 다른 프로그램을 닫고 `quality`/`balanced` 대신 `fast`로 시험해요. 이미 가장 작은 모델이면 CPU로 돌아가요. |
| `CUDA_LOAD` · 모델 올리기 실패 | 같은 모델 파일이 CPU에서는 열리는지, 준비가 완료됐는지 확인해요. |
| `CUDA_RUNTIME` · 실행 중 실패 | 같은 질문을 CPU로 보내 구분해요. CUDA만 실패하면 드라이버와 VRAM 상태를 남겨 검토해요. |
| 선택한 모델 파일 없음 · 응답 시간 초과 | 모델 준비나 응답 지연을 먼저 확인해요. 이 두 오류는 CUDA 실패로 취급하지 않아요. |

NewAI는 실행 중에 CUDA 바이너리를 내려받거나 소스 빌드하지 않아요. 준비된 바이너리가 맞지 않으면 [공식 수동 빌드 안내](https://node-llama-cpp.withcat.ai/guide/CUDA#building)를 참고하거나, 입문 단계에서는 CPU를 유지하세요. 재시작하면 다시 켜지지만 네이티브 실행이 강제 종료되면 같은 실행에서 자동 복귀할 수 없어요.

- **항상 CPU:** 실행 장치에서 **CPU**를 골라요. 파일에 저장된 에이전트라면 `"device": "cpu", "cpu_fallback": false`로 바꿀 수도 있어요.
- **CUDA를 시도하되 실패 시 CPU:** `"device": "cuda", "cpu_fallback": true`를 명시해요. 지원되는 CUDA 오류에서만 **같은 모델**을 CPU로 한 번 열어요. 결과에 `requested: cuda`, `device: cpu`, `gpu_layers: 0`과 `fallback`에 오류 이름이 보이면 CUDA 성공이 아니라 CPU로 되돌아온 상태예요.

**검증 범위:** 기존 보고서의 CPU는 실측이에요. NVIDIA가 없는 환경에서 CUDA 초기화 실패와 허용한 CPU 복귀만 확인했어요. GPU 실기기 속도, 호환성 및 실제 메모리 부족은 미검증이에요.
