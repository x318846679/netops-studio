"""使用 SQLite backup API 生成一致性数据库备份。"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.core.config import settings  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="备份 NetOps Studio SQLite 数据库")
    parser.add_argument("--output", help="备份文件路径；默认写入 data/backups/")
    args = parser.parse_args()

    source_path = settings.database.resolved_path
    if not source_path.exists():
        print(f"[失败] 数据库不存在：{source_path}")
        return 1
    if args.output:
        target_path = Path(args.output)
        if not target_path.is_absolute():
            target_path = PROJECT_ROOT / target_path
    else:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target_path = source_path.parent / "backups" / f"netops_{stamp}.db"
    target_path.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(source_path) as source, sqlite3.connect(target_path) as target:
        source.backup(target)

    print(f"[成功] 备份完成：{target_path} ({target_path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
