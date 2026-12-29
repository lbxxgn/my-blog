#!/usr/bin/env python3
"""个人智能体 MCP stdio 入口（兼容 Claude/Cursor 等客户端配置中的原脚本路径）。

具体协议实现位于 backend.integrations.mcp。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ['BACKGROUND_WORKERS_DISABLED'] = '1'
os.environ['SKIP_SECRET_KEY_CHECK'] = '1'

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / '.env', override=False)

from backend.integrations.mcp import (  # noqa: E402,F401
    PROTOCOL_FALLBACK as PROTOCOL_FALLBACK,
    _build_tool_catalog as _build_tool_catalog,
    handle_message as handle_message,
    main as main,
)

if __name__ == '__main__':
    main()
