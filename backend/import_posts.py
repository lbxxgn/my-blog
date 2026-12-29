#!/usr/bin/env python3
"""兼容入口包装：业务逻辑已迁至 backend.services.transfer.import_posts，此文件仅保留直接命令行调用兼容。

新代码与测试请直接引用 backend.services.transfer.import_posts（尤其是 monkeypatch 目标）。
"""
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from backend.services.transfer.import_posts import (  # noqa: F401
    main as main,
    import_from_json as import_from_json,
    import_from_markdown_directory as import_from_markdown_directory,
    parse_frontmatter as parse_frontmatter,
)

if __name__ == '__main__':
    sys.exit(main())
