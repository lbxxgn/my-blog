#!/usr/bin/env python3
"""兼容入口包装：业务逻辑已迁至 backend.services.db_maintenance，此文件仅保留直接命令行调用兼容。

新代码与测试请直接引用 backend.services.db_maintenance（尤其是 monkeypatch 目标）。
"""
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from backend.services.db_maintenance import (  # noqa: F401
    main as main,
    check_database as check_database,
    backup_database as backup_database,
    vacuum_database as vacuum_database,
    reindex_database as reindex_database,
    fix_database as fix_database,
)

if __name__ == '__main__':
    sys.exit(main())
