@echo off
chcp 65001 >nul
rem SpeedCut PC render worker launcher (Windows).
rem Task Scheduler "SpeedCut Render Worker" runs this at logon and every 5 minutes (install-worker.ps1).
rem Only one worker runs: a second copy exits with code 3 and this script stops quietly.
rem Keep this file and the log outside %LOCALAPPDATA%: packaged apps see a private copy of that folder.
if not defined USERPROFILE set "USERPROFILE=C:\Users\%USERNAME%"
if not defined LOCALAPPDATA set "LOCALAPPDATA=%USERPROFILE%\AppData\Local"
set PYTHONUTF8=1
set "P=%LOCALAPPDATA%\Microsoft\WinGet\Packages"
set "PATH=%PATH%;%P%\astral-sh.uv_Microsoft.Winget.Source_8wekyb3d8bbwe;%P%\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.1-full_build\bin"
set "ROOT=%~dp0..\.."
set "LOG=%USERPROFILE%\SPEEDCUT\worker.log"
if not exist "%USERPROFILE%\SPEEDCUT" mkdir "%USERPROFILE%\SPEEDCUT"
cd /d "%ROOT%"
:loop
if exist "%LOG%" for %%A in ("%LOG%") do if %%~zA GTR 20000000 move /y "%LOG%" "%LOG%.old" >nul
"%ROOT%\.venv\Scripts\speedcut.exe" worker run >> "%LOG%" 2>&1
set CODE=%errorlevel%
if "%CODE%"=="3" exit /b 0
echo [%date% %time%] worker exited %CODE%>> "%LOG%"
ping -n 31 127.0.0.1 >nul
goto loop
