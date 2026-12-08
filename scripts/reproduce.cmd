@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0.."
python scripts\reproduce.py %*
set code=%errorlevel%
endlocal & exit /b %code%
