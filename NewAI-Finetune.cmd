@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist "model\finetune\studio.py" goto source_missing
if not exist ".venv-finetune\Scripts\python.exe" (
    py -3.11 -m venv ".venv-finetune"
    if errorlevel 1 goto python_missing
)
set "PY=.venv-finetune\Scripts\python.exe"
"%PY%" -c "from PySide6 import QtWidgets; from PIL import Image" >nul 2>nul
if errorlevel 1 (
    echo 첫 실행에 필요한 화면 도구를 설치해요. 이 단계에는 인터넷이 필요해요.
    "%PY%" -m pip install --only-binary=:all: -r "model\finetune\requirements.txt"
    if errorlevel 1 goto install_failed
)
"%PY%" -m model.finetune %*
if errorlevel 1 goto install_failed
exit /b 0

:source_missing
echo NewAI 소스 ZIP을 모두 푼 뒤 이 파일을 다시 열어 주세요.
goto failed

:python_missing
echo Python 3.11 64비트와 Python Launcher를 설치한 뒤 다시 열어 주세요.
goto failed

:install_failed
echo 작업대를 시작하지 못했어요. docs\finetune-workbench.md의 설치 안내를 확인해 주세요.

:failed
if /I not "%~1"=="--smoke" pause
exit /b 1
