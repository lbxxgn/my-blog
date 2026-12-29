#!/usr/bin/env python3
"""兼容入口包装：业务逻辑已迁至 backend.services.transfer.export，此文件仅保留直接命令行调用兼容。

新代码与测试请直接引用 backend.services.transfer.export（尤其是 monkeypatch 目标）。
"""
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from backend.services.transfer.export import (  # noqa: F401
    main as main,
    export_all_posts_to_markdown as export_all_posts_to_markdown,
    export_to_json as export_to_json,
    export_full_archive as export_full_archive,
)

if __name__ == '__main__':
    sys.exit(main())
