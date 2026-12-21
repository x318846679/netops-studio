#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3.12}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  PYTHON_BIN=python3
fi

if [ ! -d backend/.venv ]; then
  echo "[1/3] 创建虚拟环境..."
  "$PYTHON_BIN" -m venv backend/.venv
fi
if ! backend/.venv/bin/python -c "import fastapi" >/dev/null 2>&1; then
  echo "[2/3] 安装依赖..."
  backend/.venv/bin/python -m pip install -r backend/requirements.txt
fi

echo "[3/3] 启动服务..."
backend/.venv/bin/python scripts/serverctl.py start
