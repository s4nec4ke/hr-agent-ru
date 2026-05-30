@echo off
cd /d %~dp0
echo ========================================
echo   HR Collector - Fetching vacancies
echo ========================================
echo.
venv\Scripts\python.exe -m tg_collector.main
pause
