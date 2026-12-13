@echo off
cd /d "%~dp0"
python -m adapters.ui --port 8765 --open-browser
if errorlevel 1 pause
