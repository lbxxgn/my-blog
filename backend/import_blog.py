#!/usr/bin/env python3
"""兼容入口包装：业务逻辑已迁至 backend.services.transfer.netease，此文件仅保留直接命令行调用兼容。

新代码与测试请直接引用 backend.services.transfer.netease（尤其是 monkeypatch 目标）。
"""
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from backend.services.transfer.netease import (  # noqa: F401
    main as main,
    import_blogs_from_xml as import_blogs_from_xml,
)

if __name__ == '__main__':
    sys.exit(main())
