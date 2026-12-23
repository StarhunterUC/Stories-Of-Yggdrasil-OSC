@echo off
setlocal
set "SOY_NPC_DEV_TEST=1"
if not exist "%LOCALAPPDATA%" exit /b 1
set "APPDATA=%LOCALAPPDATA%\StoriesOSC-TB19-NPC-DevProfile"
cd /d "%~dp0"
if not exist "NPC_MODE_DEV_ONLY.marker" exit /b 1
start "" "Stories Of Yggdrasil OSC.exe"
