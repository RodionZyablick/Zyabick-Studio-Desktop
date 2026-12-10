@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"
if /i "%PROCESSOR_ARCHITECTURE%"=="AMD64" goto ready
if /i "%PROCESSOR_ARCHITEW6432%"=="AMD64" goto ready
echo This portable build is for Windows x64.
pause
exit /b 1
:ready
if not exist "runtime\python.exe" goto incomplete
"runtime\python.exe" windows_setup.py --check
if not errorlevel 1 goto launch
echo First launch: download verified FFmpeg into the app folder, about 109 MB.
echo No system installation. If this is a restricted PC, follow your IT policy.
choice /M "Download FFmpeg and start"
if errorlevel 2 exit /b 0
"runtime\python.exe" windows_setup.py
if errorlevel 1 goto failed
:launch
"runtime\python.exe" desktop.py %*
if errorlevel 1 goto failed
exit /b 0
:failed
echo Launch stopped. Run CHECK-START.cmd for a short diagnostic report.
pause
exit /b 1
:incomplete
echo Extract the entire ZIP first. runtime\python.exe is missing.
pause
exit /b 1
