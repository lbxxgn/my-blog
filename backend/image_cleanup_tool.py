#!/usr/bin/env python3
"""兼容入口包装：业务逻辑已迁至 backend.services.media_cleanup，此文件仅保留直接命令行调用兼容。

新代码与测试请直接引用 backend.services.media_cleanup（尤其是 monkeypatch 目标）。
"""
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from backend.services.media_cleanup import (  # noqa: F401
    main as main,
    clean_local_images as clean_local_images,
    clean_all_images as clean_all_images,
    fast_clean_invalid_domains as fast_clean_invalid_domains,
    check_external_images as check_external_images,
)

if __name__ == '__main__':
    sys.exit(main())
