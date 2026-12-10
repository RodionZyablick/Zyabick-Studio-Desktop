@echo off
setlocal
cd /d "%~dp0"
echo Optional: local speech recognition and YouTube integration, about 110 MB.
echo The speech model downloads separately on first recognition.
choice /M "Download optional tools"
if errorlevel 2 exit /b 0
"runtime\python.exe" portable_extras.py
pause
