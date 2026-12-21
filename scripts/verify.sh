#!/usr/bin/env bash
# NetOps Studio 一键验证：后端全量测试 + 前端类型检查/单测/生产构建
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"

SKIP_BACKEND=0
SKIP_FRONTEND=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --skip-backend) SKIP_BACKEND=1 ;;
    --skip-frontend) SKIP_FRONTEND=1 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
  shift
done

run_step() {
  printf '\n== %s ==\n' "$1"
  shift
  "$@"
}

if [ "$SKIP_BACKEND" -eq 0 ]; then
  PYTHON="$BACKEND/.venv/Scripts/python.exe"
  if [ ! -x "$PYTHON" ]; then
    PYTHON="$BACKEND/.venv/bin/python"
  fi
  if [ ! -x "$PYTHON" ]; then
    echo "未找到后端虚拟环境，请先创建 backend/.venv 并安装 backend/requirements.txt" >&2
    exit 1
  fi
  run_step "后端全量 pytest" sh -c "cd '$BACKEND' && '$PYTHON' -m pytest -q --tb=short -p no:logging"
fi

if [ "$SKIP_FRONTEND" -eq 0 ]; then
  if [ ! -d "$FRONTEND/node_modules" ]; then
    echo "未找到前端依赖，请先执行：cd frontend && npm ci" >&2
    exit 1
  fi
  run_step "前端 TypeScript 类型检查" sh -c "cd '$FRONTEND' && npx tsc -b --pretty false"
  run_step "前端单元测试" sh -c "cd '$FRONTEND' && npm test"
  run_step "前端生产构建" sh -c "cd '$FRONTEND' && GOMAXPROCS=2 NODE_OPTIONS=--max-old-space-size=2048 npm run build"
fi

printf '\n全部验证通过。\n'
