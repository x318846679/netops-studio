@echo off
title NetOps Studio - Start
cd /d "%~dp0"

rem === 1. Force UTF-8 for Python/pip: requirements.txt has UTF-8 comments; GBK decode fails ===
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

set PY=C:\Users\Administrator\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe
if not exist "%PY%" set PY=python

rem === 2. Python venv and backend dependencies ===
if not exist backend\.venv\Scripts\python.exe (
  echo [1/6] Creating virtual environment...
  "%PY%" -m venv backend\.venv
)
if not exist backend\.venv\Scripts\uvicorn.exe (
  echo [2/6] Installing backend dependencies...
  backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
)

rem === 3. H5 RDP gateway deps: auto npm install if missing; skip cleanly without Node.js ===
echo [3/6] Checking H5 RDP gateway dependencies...
where npm >nul 2>&1
if errorlevel 1 (
  echo [skip] npm not found - H5 remote desktop unavailable; main service continues.
) else (
  if not exist "backend\rdp-gateway\node_modules" (
    echo [install] Installing gateway dependencies via npm...
    pushd "backend\rdp-gateway"
    call npm install --no-audit --no-fund
    popd
  )
)

rem === 4. Rotate old logs before start to keep troubleshooting clean ===
echo [4/6] Rotating old logs...
if not exist "data\logs" mkdir "data\logs" >nul 2>&1
if exist "data\logs\server.log" move /Y "data\logs\server.log" "data\logs\server.log.old" >nul 2>&1
if exist "data\logs\rdp-gateway.log" move /Y "data\logs\rdp-gateway.log" "data\logs\rdp-gateway.log.old" >nul 2>&1

rem === 5. Start backend; gateway starts only after /health OK and key exists (enforced by serverctl) ===
echo [5/6] Starting service in background...
"%PY%" scripts\serverctl.py start

rem Explicit readiness confirmation: backend health gate + shared key must both be ready.
if exist "data\rdp_gateway.key" (
  echo [ok] Backend healthy and gateway key ready: data\rdp_gateway.key
) else (
  echo [warn] Gateway key missing - H5 remote desktop unavailable until backend initializes it.
)

rem === 6. Open browser ===
echo [6/6] Opening browser...
start "" http://127.0.0.1:8700
timeout /t 2 >nul
