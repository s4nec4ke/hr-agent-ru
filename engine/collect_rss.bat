@echo off
chcp 65001 > nul
pushd "%~dp0"
.\venv\Scripts\python.exe -m rss_collector.main
popd
