#!/usr/bin/env python3
"""个人博客智能体 MCP stdio 服务端（零第三方依赖，实现 JSON-RPC 2.0 over stdio）。

在 Claude Desktop / Cursor 等 MCP 客户端配置示例（Windows/macOS/Linux 同格式）：
{
  "mcpServers": {
    "my-blog-agent": {
      "command": "/path/to/my-blog/.venv/bin/python",
      "args": ["/path/to/my-blog/scripts/mcp_server.py", "--user-id", "1"],
      "cwd": "/path/to/my-blog"
    }
  }
}
只开放只读工具（含 recall_memory）：加参数 `--read-only`。
协议说明：stdio 传输采用每行一条 JSON-RPC 消息（换行分隔），stdout 只输出协议消息，日志只写 stderr。
"""

import argparse
import contextlib
import json
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['BACKGROUND_WORKERS_DISABLED'] = '1'
os.environ['SKIP_SECRET_KEY_CHECK'] = '1'

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / '.env', override=False)

logging.basicConfig(stream=sys.stderr, level=logging.INFO)
logger = logging.getLogger('mcp_server')

PROTOCOL_FALLBACK = '2024-11-05'


def _default_user_id():
    from backend.models.db import get_db_context
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT id FROM users WHERE is_active = 1 ORDER BY CASE WHEN role = 'admin' THEN 0 ELSE 1 END, id ASC LIMIT 1"
        ).fetchone()
    if not row:
        raise RuntimeError('数据库中没有可用用户，请用 --user-id 指定')
    return int(row['id'])


def _build_tool_catalog(allowed_groups, allowed_names):
    from backend.services.agent.tools import TOOL_REGISTRY
    tools = []
    for name, entry in TOOL_REGISTRY.items():
        if entry['group'] not in allowed_groups:
            continue
        if allowed_names is not None and name not in allowed_names:
            continue
        fn = entry['spec']['function']
        tools.append({
            'name': fn['name'],
            'description': fn.get('description') or '',
            'inputSchema': fn.get('parameters') or {'type': 'object', 'properties': {}},
        })
    return tools


def handle_message(req, user_id, allowed_groups, allowed_names, catalog):
    from backend.services.agent.tools import execute_agent_tool

    if not isinstance(req, dict) or req.get('jsonrpc') != '2.0':
        return None
    method = req.get('method')
    req_id = req.get('id')
    is_notification = 'id' not in req

    if method == 'initialize':
        params = req.get('params') or {}
        result = {
            'protocolVersion': params.get('protocolVersion') or PROTOCOL_FALLBACK,
            'capabilities': {'tools': {'listChanged': False}},
            'serverInfo': {'name': 'my-blog-personal-agent', 'version': '1.0.0'},
        }
        return {'jsonrpc': '2.0', 'id': req_id, 'result': result}
    if method in ('notifications/initialized', 'notifications/cancelled', 'initialized'):
        return None
    if method == 'ping':
        return {'jsonrpc': '2.0', 'id': req_id, 'result': {}}
    if method == 'tools/list':
        return {'jsonrpc': '2.0', 'id': req_id, 'result': {'tools': catalog}}
    if method == 'tools/call':
        params = req.get('params') or {}
        name = str(params.get('name') or '')
        args = params.get('arguments') or {}
        out_str, _record = execute_agent_tool(
            user_id, name, args,
            allowed_groups=allowed_groups, allowed_tool_names=allowed_names,
        )
        try:
            data = json.loads(out_str)
            is_error = not bool(data.get('ok', True)) if isinstance(data, dict) else False
        except json.JSONDecodeError:
            is_error = False
        result = {
            'content': [{'type': 'text', 'text': out_str}],
            'isError': is_error,
        }
        try:
            structured = json.loads(out_str)
            if isinstance(structured, dict):
                result['structuredContent'] = structured
        except json.JSONDecodeError:
            pass
        return {'jsonrpc': '2.0', 'id': req_id, 'result': result}

    if is_notification:
        return None
    return {'jsonrpc': '2.0', 'id': req_id, 'error': {'code': -32601, 'message': f'Method not found: {method}'}}


def main():
    parser = argparse.ArgumentParser(description='个人博客智能体 MCP stdio Server')
    parser.add_argument('--user-id', type=int, default=None, help='以哪个用户身份读取数据（默认取首个管理员/用户）')
    parser.add_argument('--read-only', action='store_true', help='只开放只读检索/时间线/全文/列表工具与 recall_memory')
    args = parser.parse_args()

    from backend.services.agent.tools import (
        ALL_TOOL_GROUPS,
        TOOL_GROUP_READ,
        TOOL_REGISTRY,
    )

    allowed_groups = ALL_TOOL_GROUPS
    if args.read_only:
        allowed_names = {name for name, entry in TOOL_REGISTRY.items() if entry['group'] == TOOL_GROUP_READ}
        allowed_names.add('recall_memory')
    else:
        allowed_names = None

    catalog = _build_tool_catalog(allowed_groups, allowed_names)
    final_allowed_names = allowed_names

    real_stdout = sys.stdout
    # MCP stdio 协议要求 stdout 只允许协议帧：库内部任何 print 一律重定向到 stderr
    with contextlib.redirect_stdout(sys.stderr):
        from backend.app import app

    with app.app_context():
        user_id = args.user_id or int(os.environ.get('AGENT_USER_ID') or 0) or _default_user_id()

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            resp = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Parse error'}}
            real_stdout.write(json.dumps(resp, ensure_ascii=False) + '\n')
            real_stdout.flush()
            continue

        try:
            with contextlib.redirect_stdout(sys.stderr), app.app_context():
                resp = handle_message(req, user_id, allowed_groups, final_allowed_names, catalog)
        except Exception as exc:
            logger.exception('处理 MCP 请求异常')
            req_id = req.get('id') if isinstance(req, dict) else None
            if isinstance(req, dict) and 'id' not in req:
                continue
            resp = {'jsonrpc': '2.0', 'id': req_id, 'error': {'code': -32603, 'message': str(exc)[:200]}}
        if resp is not None:
            real_stdout.write(json.dumps(resp, ensure_ascii=False) + '\n')
            real_stdout.flush()


if __name__ == '__main__':
    main()
