@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title No Man's Sky - Obnovenie povodnych suborov

call "%~dp0SPUSTIT_PREKLAD_TOOL.bat" --restore
exit /b %ERRORLEVEL%
