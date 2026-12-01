@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist "package-lock.json" (
    echo NewAI ZIP을 모두 풀고 NewAI.cmd를 다시 열어 주세요.
    if /I not "%~1"=="--smoke" pause
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    if /I "%~1"=="--smoke" (
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\prepare-python.ps1" -CheckOnly
    ) else (
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\prepare-python.ps1"
    )
    if errorlevel 1 goto python_missing
)
".venv\Scripts\python.exe" -c "from PySide6 import QtWidgets; import keyring" >nul 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r "integrations\ai-project\requirements-studio.txt"
    if errorlevel 1 goto install_failed
)
".venv\Scripts\python.exe" -c "from PySide6 import QtMultimedia" >nul 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r "integrations\ai-project\requirements-studio-audio.txt"
    if errorlevel 1 echo 장면 음성 장치 도구를 준비하지 못했어요. 텍스트 작업대는 계속 열어요.
)
if /I "%~1"=="--smoke" (
    ".venv\Scripts\python.exe" "integrations\ai-project\ua_studio.py" --smoke
) else (
    ".venv\Scripts\python.exe" "integrations\ai-project\ua_studio.py"
)
if errorlevel 1 goto install_failed
exit /b 0

:python_missing
echo Windows용 Python 3.11을 py 실행 도구와 함께 설치해 주세요.
echo https://www.python.org/downloads/windows/
if /I not "%~1"=="--smoke" pause
exit /b 1

:install_failed
echo 설치를 끝내지 못했어요. 인터넷 연결을 확인하고 이 파일을 다시 열어 주세요.
if /I not "%~1"=="--smoke" pause
exit /b 1
