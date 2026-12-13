@echo off
setlocal EnableExtensions
title SubtitleOCR portable build
cd /d "%~dp0"
set "ROOT=%CD%"
set "DIST=%ROOT%\dist\SubtitleOCR_portable"
set "ZIP=%ROOT%\SubtitleOCR_portable_asr.zip"
set "PY=%ROOT%\build\runtime\python.exe"

echo ==================================================
echo   Build SubtitleOCR portable package
echo ==================================================

if not exist "%PY%" goto :NO_RUNTIME
if not exist "%ROOT%\tools\ffmpeg.exe" goto :NO_FFMPEG
if not exist "%ROOT%\models\det\inference.pdmodel" goto :NO_MODEL
if not exist "%ROOT%\models\rec\inference.pdmodel" goto :NO_MODEL
if not exist "%ROOT%\app\main.py" goto :NO_SRC

echo [1/6] Cleaning dist ...
if exist "%ROOT%\dist" rmdir /s /q "%ROOT%\dist"
mkdir "%DIST%" 2>nul
if not exist "%DIST%" (
    echo [ERROR] Cannot create dist folder
    goto :FAIL
)

echo [2/6] Copying program files ...
robocopy "%ROOT%\app" "%DIST%\app" /E /XD __pycache__ /XF *.pyc /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto :COPY_FAIL
robocopy "%ROOT%\docs" "%DIST%\docs" /E /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto :COPY_FAIL
copy /y "%ROOT%\start.bat" "%DIST%\start.bat" >nul
copy /y "%ROOT%\start.sh" "%DIST%\start.sh" >nul
copy /y "%ROOT%\run.py" "%DIST%\run.py" >nul
copy /y "%ROOT%\README.md" "%DIST%\README.md" >nul
copy /y "%ROOT%\requirements.txt" "%DIST%\requirements.txt" >nul

echo [3/6] Copying runtime (about 1 GB, please wait) ...
robocopy "%ROOT%\build\runtime" "%DIST%\runtime" /E /XD __pycache__ /XF *.pyc *.pyo /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto :COPY_FAIL

echo [4/6] Copying tools and models ...
robocopy "%ROOT%\tools" "%DIST%\tools" /E /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto :COPY_FAIL
robocopy "%ROOT%\models" "%DIST%\models" /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto :COPY_FAIL

echo [5/6] Removing bytecode and temporary files ...
for /d /r "%DIST%" %%d in (__pycache__) do @if exist "%%d" rmdir /s /q "%%d"
del /s /q "%DIST%\*.pyc" 2>nul
del /s /q "%DIST%\*.pyo" 2>nul
del /s /q "%DIST%\*.log" 2>nul
if exist "%DIST%\runtime\Lib\site-packages\pip" rmdir /s /q "%DIST%\runtime\Lib\site-packages\pip"
echo SubtitleOCR 1.1.0 portable ^(with ASR^) > "%DIST%\VERSION.txt"

echo [6/6] Creating zip (may take a few minutes) ...
"%PY%" -X utf8 "%ROOT%\build\make_zip.py" "%DIST%" "%ZIP%"
if errorlevel 1 goto :ZIP_FAIL

echo.
echo ==================================================
echo   Build finished
echo   zip  : %ZIP%
for %%F in ("%ZIP%") do echo   size : %%~zF bytes
echo ==================================================
echo.
pause
exit /b 0

:NO_RUNTIME
echo [ERROR] Missing build\runtime\python.exe. See docs\BUILD.md first.
goto :FAIL
:NO_FFMPEG
echo [ERROR] Missing tools\ffmpeg.exe
goto :FAIL
:NO_MODEL
echo [ERROR] Missing offline models in models\det or models\rec
goto :FAIL
:NO_SRC
echo [ERROR] Missing app\main.py
goto :FAIL
:COPY_FAIL
echo [ERROR] Copy failed (robocopy exit %errorlevel%). Check disk space / locked files.
goto :FAIL
:ZIP_FAIL
echo [ERROR] Zip creation failed.
goto :FAIL

:FAIL
echo.
echo Build aborted. Fix the issue above and retry.
pause
exit /b 1
