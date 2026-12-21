@echo off
title NetOps Studio - Stop
cd /d "%~dp0"
set PY=C:\Users\Administrator\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe
if not exist "%PY%" set PY=python
"%PY%" scripts\serverctl.py stop
timeout /t 2 >nul
