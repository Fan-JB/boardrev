@echo off
setlocal
python "%~dp0fetch_official.py"
exit /b %errorlevel%
