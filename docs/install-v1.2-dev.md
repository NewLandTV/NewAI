# 설치 및 장비 점검 · NewAI v1.2.0-dev

[테스트판](https://github.com/NewLandTV/NewAI/releases/tag/v1.2.0-dev)에서 **`NewAI-v1.2.0-dev-windows.zip`**을 받아요. 같은 페이지의 `SHA256SUMS.txt`로 확인할 수 있어요. 이전 설치와 **다른 폴더**에 ZIP을 전부 풀고 `Install-NewAI.cmd`를 열어요. 서명된 EXE/MSI 설치 파일은 아니에요. [Python 3.11](https://www.python.org/downloads/windows/)(64비트, `py` 포함)과 [Node.js 24](https://nodejs.org/en/download)(npm 포함)가 필요해요.

**모델 → 선택한 모델과 연결 도구 준비**를 누른 뒤 **유아 시험 답변 보기**부터 확인하세요. 음성을 쓰려면 준비 전에 해당 탭에서 켜고, `ffplay`가 포함된 [FFmpeg](https://ffmpeg.org/download.html#build-windows)를 설치해 실행 경로에 추가해요. Ai-project의 기존 환경에 작업대를 설치하지 마세요. 텍스트 연동은 **앱 연동 → Ai-project 폴더 선택 → Ai-project에 선택 모듈 추가** 후 `/run newai_ua_dev_v12`로 열어요.

## 방송 전에 비공개로 점검해요

1. **OBS 자막 연결 확인**은 텍스트 소스를 읽기만 해요. **시험 문구 소리 내어 재생**은 바로 소리가 나므로 송출 전에 눌러 보세요.
2. VTube Studio에서 Live2D 모델을 열고 플러그인 API를 켜요. 작업대의 포트를 맞춘 뒤 **권한과 입력 확인**을 눌러요. **입 열기 시험**, **좌우 시선 시험**, **고개 움직임 시험**을 각각 눌러 화면의 캐릭터가 움직이는지 보세요. 신호는 받았는데 움직이지 않으면 [모델 매핑 안내](../integrations/ai-project/README.md#vtube-studio)를 확인하세요.
3. **수동 승인으로 시작**으로 리허설을 열고 답 하나는 `공개`, 다음 답은 빈 입력으로 건너뛰어 보세요. VTube Studio가 끊겨도 자막과 음성이 유지되는지, 다시 열었을 때 모션이 돌아오는지, 중지하면 기존 추적으로 돌아가는지 확인하세요. 입이 음성에 맞는지는 장비에서 직접 보세요.
4. 비공개 방송의 영상 ID를 넣고 **이번 연결에서 자동 출력**을 선택해요. 시작 뒤 보낸 새 `!ua` 질문만 받아요. 상태가 **검사를 통과한 답을 내보냈어요**인지, 건너뛴 경우 자막·음성이 그대로인지 확인하세요. 자동 욕설 검사는 완벽하지 않으니 운영자가 지켜봐 주세요.
5. **자동 출력 중지** 또는 콘솔의 **Ctrl+C**로 종료해요. 기존 자막은 남을 수 있어요. 작업대를 다시 열면 방송은 자동 시작되지 않고, 수동 모드가 기본이에요.

실기기 결과는 [PR #3](https://github.com/NewLandTV/NewAI/pull/3)에 OS, VTube Studio 버전, 사용한 입력 매핑, 기대한 동작과 실제 동작을 적어 주세요. 채팅 원문·계정값·VTube Studio 토큰은 제외해 주세요. 이 테스트판에서 3D나 기존 캐릭터 아트는 바꾸지 않았어요.
