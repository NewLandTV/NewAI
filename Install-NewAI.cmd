@echo off
setlocal
cd /d "%~dp0"
if not exist "package-lock.json" (
    echo Extract the entire NewAI ZIP before running this launcher.
    if /I not "%~1"=="--smoke" pause
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    py -3.11 -m venv .venv
    if errorlevel 1 goto python_missing
)
".venv\Scripts\python.exe" -c "import PySide6, keyring" >nul 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r "integrations\ai-project\requirements-studio.txt"
    if errorlevel 1 goto install_failed
)
if /I "%~1"=="--smoke" (
    ".venv\Scripts\python.exe" "integrations\ai-project\ua_studio.py" --smoke
) else (
    ".venv\Scripts\python.exe" "integrations\ai-project\ua_studio.py"
)
if errorlevel 1 goto install_failed
exit /b 0

:python_missing
echo Install Python 3.11 for Windows including the py launcher:
echo https://www.python.org/downloads/windows/
if /I not "%~1"=="--smoke" pause
exit /b 1

:install_failed
echo Setup did not complete. Check the network and run Install-NewAI.cmd again.
if /I not "%~1"=="--smoke" pause
exit /b 1
