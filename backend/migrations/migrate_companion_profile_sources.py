"""完整画像来源统计（027）：记录资料卡与记忆的纳入数量。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import add_columns_if_missing, table_exists


def migrate():
    with transaction() as conn:
        if table_exists(conn, 'companion_profile'):
            add_columns_if_missing(conn, 'companion_profile', [
                ('memory_count', 'INTEGER NOT NULL DEFAULT 0'),
                ('profile_card_count', 'INTEGER NOT NULL DEFAULT 0'),
            ])
    print('✅ 完整画像来源统计（027）字段已就绪')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '完整画像来源统计 - 数据库迁移'))
