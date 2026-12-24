@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
where py >nul 2>nul || (echo Please install Python from python.org first & pause & exit /b)
py research\journal.py
pause
