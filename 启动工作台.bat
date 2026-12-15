@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0"
if errorlevel 1 exit /b 1
set "FCT_VERSION=unknown"
if exist VERSION set /p FCT_VERSION=<VERSION
title Futures Cost Terminal v%FCT_VERSION% - CNEquity Futures

py -3 --version >nul 2>&1
if errorlevel 1 goto use_python
py -3 launcher.py
goto finished

:use_python
python --version >nul 2>&1
if errorlevel 1 goto no_python
python launcher.py
goto finished

:no_python
echo [ERROR] Python unavailable. Install Python 3.11 or newer, then try again.
set "FCT_EXIT_CODE=1"
goto close_window

:finished
set "FCT_EXIT_CODE=%errorlevel%"

:close_window
if not "%FCT_EXIT_CODE%"=="0" pause
popd
exit /b %FCT_EXIT_CODE%
