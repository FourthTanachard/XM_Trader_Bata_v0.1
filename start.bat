@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
where py >nul 2>nul || (echo Please install Python from python.org first & pause & exit /b)
if not exist venv\Scripts\python.exe py -m venv venv
venv\Scripts\python -c "import playwright, openpyxl" 2>nul || venv\Scripts\python -m pip install playwright openpyxl
venv\Scripts\python xm_reader.py
pause
