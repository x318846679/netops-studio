@echo off
title NetOps Studio - Status
cd /d "%~dp0"
set PY=C:\Users\Administrator\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe
if not exist "%PY%" set PY=python
"%PY%" scripts\serverctl.py status
timeout /t 3 >nul
