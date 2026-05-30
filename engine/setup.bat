@echo off
cd /d %~dp0
echo ========================================
echo   HR Bot - Setup
echo ========================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python not found!
    echo Install Python 3.10+ from https://www.python.org/downloads/
    pause & exit /b 1
)

echo [1/4] Creating virtual environment...
python -m venv venv
if errorlevel 1 ( echo ERROR: venv failed & pause & exit /b 1 )

echo [2/4] Installing dependencies...
venv\Scripts\python.exe -m pip install --upgrade pip
venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 ( echo ERROR: pip install failed & pause & exit /b 1 )

echo [3/4] Setting up config...
if not exist config\.env (
    copy config\.env.example config\.env
    echo.
    echo Fill in config\.env with your Telegram API credentials:
    echo   TELEGRAM_API_ID  - from my.telegram.org
    echo   TELEGRAM_API_HASH - from my.telegram.org
    echo.
    notepad config\.env
)

echo [4/4] Creating directories...
if not exist data        mkdir data
if not exist ..\profile  mkdir ..\profile
if not exist ..\exports  mkdir ..\exports

echo.
echo ========================================
echo   Setup complete!
echo ========================================
echo.
echo Next: run collect_tg.bat (Telegram) and/or collect_rss.bat (RSS) to gather vacancies.
echo Then open Claude Code and ask: "покажи новые вакансии"
echo.
pause
