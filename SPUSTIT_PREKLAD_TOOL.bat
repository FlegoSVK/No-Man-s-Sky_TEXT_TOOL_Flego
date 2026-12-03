@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title No Man's Sky - Slovensky lokalizacny nastroj | Autor: Flego

if exist "%~dp0No Man's Sky_TEXT_TOOL_Flego.exe" (
    "%~dp0No Man's Sky_TEXT_TOOL_Flego.exe" --no-pause %*
    set "RC=%ERRORLEVEL%"
    goto :done
)

set "PY_CMD="
if exist "C:\Python314\python.exe" set "PY_CMD=C:\Python314\python.exe"
if not defined PY_CMD (
    py -3.14 -c "import sys" >nul 2>&1
    if not errorlevel 1 set "PY_CMD=py -3.14"
)
if not defined PY_CMD (
    py -3 -c "import sys" >nul 2>&1
    if not errorlevel 1 set "PY_CMD=py -3"
)
if not defined PY_CMD (
    where python >nul 2>&1
    if not errorlevel 1 set "PY_CMD=python"
)

if not defined PY_CMD (
    echo [CHYBA] Chybaju No Man's Sky_TEXT_TOOL_Flego.exe aj Python 3.14+.
    pause
    exit /b 1
)

%PY_CMD% "%~dp0nms_text_tool.py" --no-pause %*
set "RC=%ERRORLEVEL%"

:done
echo.
if not "%RC%"=="0" (
    echo [CHYBA] Nastroj skoncil s kodom %RC%.
)
pause
exit /b %RC%
