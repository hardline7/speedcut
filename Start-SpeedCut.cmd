@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not "%~1"=="setup" if exist ".venv\Scripts\speedcut.exe" if exist "dashboard\static\index.html" if exist ".local\setup-ok" goto run
set "MISSING="
where git >nul 2>nul || set "MISSING=%MISSING% Git.Git"
where uv >nul 2>nul || set "MISSING=%MISSING% astral-sh.uv"
where npm >nul 2>nul || set "MISSING=%MISSING% OpenJS.NodeJS.LTS"
where go >nul 2>nul || set "MISSING=%MISSING% GoLang.Go"
where ffprobe >nul 2>nul || set "MISSING=%MISSING% Gyan.FFmpeg"
if not defined MISSING goto setup
echo 먼저 다음 프로그램이 필요합니다.
echo %MISSING%
where winget >nul 2>nul || goto nowinget
choice /C YN /M "Windows 패키지 관리자로 설치할까요?"
if errorlevel 2 exit /b 1
for %%A in (%MISSING%) do (
    winget install --exact --id %%A --source winget
    if errorlevel 1 goto failed
)
echo 이 창을 닫고 Start-SpeedCut.cmd를 다시 여세요.
echo 설치한 프로그램이 다시 표시되면 Windows에서 로그아웃한 뒤 로그인하세요.
pause
exit /b 0

:setup
echo 처음 설치하는 동안 이 창을 열어 두세요.
set "OPTIONS="
choice /C YN /M "VoiceStudio, Concat, 받아쓰기 모델도 함께 설치할까요? 여유 공간 30GB 권장"
if errorlevel 1 if not errorlevel 2 set "OPTIONS=--full"
uv run --no-project --python 3.12 python scripts\setup.py %OPTIONS%
if errorlevel 3 goto failed
if errorlevel 2 goto run
if errorlevel 1 goto failed
:run
echo 브라우저가 열리면 사용하세요. 종료하려면 이 창에서 Ctrl+C를 누르세요.
".venv\Scripts\speedcut.exe" dash
if errorlevel 1 goto failed
exit /b 0
:nowinget
echo Microsoft Store에서 앱 설치 관리자(App Installer)를 설치한 뒤 다시 여세요.
pause
exit /b 1
:failed
echo 위 오류를 확인하세요. 폴더의 README.md에 해결 방법이 있습니다.
pause
exit /b 1
