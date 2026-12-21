@echo off
title NetOps Studio - Start
cd /d "%~dp0"

set PY=C:\Users\Administrator\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe
if not exist "%PY%" set PY=python

if not exist backend\.venv\Scripts\python.exe (
  echo [1/3] Creating virtual environment...
  "%PY%" -m venv backend\.venv
)
if not exist backend\.venv\Scripts\uvicorn.exe (
  echo [2/3] Installing dependencies...
  backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
)

echo [3/3] Starting service in background...
"%PY%" scripts\serverctl.py start

start "" http://127.0.0.1:8700
timeout /t 2 >nul
