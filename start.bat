@echo off
setlocal EnableExtensions
title SubtitleOCR

rem ---- 1. Go to the folder containing this script (supports spaces / Chinese paths / USB) ----
cd /d "%~dp0"
if errorlevel 1 (
    echo [ERROR] Cannot enter program folder: %~dp0
    pause
    exit /b 1
)
set "ROOT=%CD%"
set "PY=%ROOT%\runtime\python.exe"
set "PYW=%ROOT%\runtime\pythonw.exe"

rem ---- 2. Prefer bundled runtime and FFmpeg ----
set "PATH=%ROOT%\runtime;%ROOT%\runtime\Scripts;%ROOT%\tools;%PATH%"
set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"

rem Portable mode: if a "data" folder exists next to this script, keep cache/config there
if exist "%ROOT%\data\" set "SUBOCR_DATA_DIR=%ROOT%\data"

echo ============================================
echo   SubtitleOCR is starting, please wait...
echo   Folder: %ROOT%
echo ============================================

rem ---- 3. Check bundled runtime ----
if not exist "%PY%" goto :NO_RUNTIME
if not exist "%PYW%" goto :NO_RUNTIME
if not exist "%ROOT%\tools\ffmpeg.exe" goto :NO_FFMPEG
if not exist "%ROOT%\models\det\" goto :NO_MODELS

rem ---- 4. Preflight import test (catches most environment problems) ----
"%PY%" -X utf8 -c "import PySide6, cv2, numpy, rapidfuzz, openpyxl; import app.main" 2> "%TEMP%\subtitleocr_startup.log"
if errorlevel 1 goto :START_FAIL

rem ---- 5. Launch without a console window ----
start "" "%PYW%" -X utf8 -m app.main %*
exit /b 0

:NO_RUNTIME
echo [ERROR] Bundled Python runtime not found:
echo         %PY%
echo Please extract the whole zip again. Do not move the runtime folder.
goto :HOLD

:NO_FFMPEG
echo [ERROR] tools\ffmpeg.exe not found.
echo Please extract the whole zip again (do not copy start.bat alone).
goto :HOLD

:NO_MODELS
echo [ERROR] Offline OCR models not found: models\det
echo The models folder must stay next to start.bat.
goto :HOLD

:START_FAIL
echo [ERROR] Startup self-check failed. Details:
echo --------------------------------------------
if exist "%TEMP%\subtitleocr_startup.log" type "%TEMP%\subtitleocr_startup.log"
echo --------------------------------------------
echo Common causes: incomplete extraction, antivirus blocking dll files,
echo or archiver software corrupting the runtime folder.
goto :HOLD

:HOLD
echo.
echo Press any key to close...
pause >nul
exit /b 1
