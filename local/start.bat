@echo off
setlocal
cd /d "%~dp0"

echo [OpenFallGuard] Checking configuration...
if not exist ".env" (
    if exist ".env.example" (
        copy /y ".env.example" ".env" >nul
        echo.
        echo Created local\.env from .env.example.
        echo Please open local\.env in Notepad, fill in the 6 required lines, and run start.bat again.
        echo.
        pause
        exit /b 1
    ) else (
        echo ERROR: Missing .env file in %cd%
        pause
        exit /b 1
    )
)

set "PYTHON_CMD="
where py >nul 2>&1 && (
    py -3 --version >nul 2>&1 && set "PYTHON_CMD=py -3"
)
if not defined PYTHON_CMD (
    where python >nul 2>&1 && set "PYTHON_CMD=python"
)
if not defined PYTHON_CMD (
    echo ERROR: Python 3.11+ was not found.
    echo Please install Python from https://www.python.org/downloads/ ^(check "Add python.exe to PATH"^).
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [OpenFallGuard] Creating virtual environment (.venv)...
    %PYTHON_CMD% -m venv .venv
    if errorlevel 1 (
        echo ERROR: Failed to create virtual environment.
        pause
        exit /b 1
    )
)

echo [OpenFallGuard] Installing / verifying Python dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade --quiet pip
".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt
if errorlevel 1 (
    echo ERROR: Failed to install dependencies from requirements.txt.
    pause
    exit /b 1
)

echo [OpenFallGuard] Starting home box fall watcher...
echo Tip: Disable Windows auto-sleep / lid-close sleep so monitoring stays active 24/7.
".venv\Scripts\python.exe" app.py
if errorlevel 1 (
    echo.
    echo [OpenFallGuard] Watcher exited with an error. Check the messages above.
    pause
    exit /b 1
)
