@echo off
setlocal
set "DEST=%~dp0..\vendor\easyeda-eprj3-skill"
if exist "%DEST%\scripts\build.js" (
  echo Already present: %DEST%
  exit /b 0
)
if not exist "%~dp0..\vendor" mkdir "%~dp0..\vendor"
git clone https://github.com/easyeda/easyeda-eprj3-skill.git "%DEST%" || exit /b 1
git -C "%DEST%" checkout acb1ed3 || exit /b 1
echo Done: %DEST%
