#!/usr/bin/env python3
"""为浏览器扩展生成 API Key 的兼容命令行入口。

可在仓库任意目录运行：
    python3 extensions/browser/generate-api-key.py --username admin
    python3 extensions/browser/generate-api-key.py admin
    python3 extensions/browser/generate-api-key.py   # 交互式输入用户名

推荐直接使用 Flask CLI：
    flask --app backend.app generate-api-key --username admin

数据库连接遵循项目根目录 .env 与 DATABASE_URL 环境变量，不按当前工作目录或脚本目录猜测。
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description='为指定用户生成浏览器扩展 API Key')
    parser.add_argument('username', nargs='?', help='用户名（位置参数，兼容旧用法）')
    parser.add_argument('--username', dest='username_option', help='用户名（选项参数）')
    return parser.parse_args(argv)


def main(argv=None):
    args = _parse_args(argv)
    interactive = not (args.username_option or args.username)
    username = args.username_option or args.username
    if not username:
        try:
            username = input('Enter your username (输入用户名): ').strip()
        except EOFError:
            username = ''

    from backend.config import get_db_path
    from backend.models import get_all_users, validate_api_key
    from backend.services.api_keys import ApiKeyUserError, issue_api_key_for_username

    try:
        result = issue_api_key_for_username(username)
    except ApiKeyUserError as exc:
        print(f'❌ {exc}', file=sys.stderr)
        if interactive:
            users = get_all_users()
            if users:
                print('当前可用用户：', ', '.join(u['username'] for u in users), file=sys.stderr)
        return 1

    api_key = result['api_key']
    if validate_api_key(api_key) != result['user_id']:
        print('❌ API Key 生成后校验失败', file=sys.stderr)
        return 1

    print('=' * 60)
    print('Browser Extension - API Key Generator')
    print('=' * 60)
    print(f'数据库: {get_db_path()}')
    print(f"用户: {result['username']} (ID: {result['user_id']})")
    print('API Key（请复制保存，明文仅显示这一次）:')
    print(api_key)
    print('下一步：在扩展弹窗 → 设置中填入站点地址与该 API Key。')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('\n❌ 已取消', file=sys.stderr)
        sys.exit(1)
