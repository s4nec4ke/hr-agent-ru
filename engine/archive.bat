@echo off
cd /d %~dp0
echo ========================================
echo   Archive Runner - moving old vacancies
echo ========================================
echo.
venv\Scripts\python.exe -m archive_runner.main
pause
