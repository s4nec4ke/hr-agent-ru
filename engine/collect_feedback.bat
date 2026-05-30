@echo off
cd /d %~dp0
echo ========================================
echo   Feedback Collector - Fetching DM replies
echo ========================================
echo.
venv\Scripts\python.exe -m feedback_collector.main
pause
