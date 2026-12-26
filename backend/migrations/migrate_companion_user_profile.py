"""伴侣用户资料卡（026）：称呼与“关于我”长期信息。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import add_columns_if_missing, table_exists


def migrate():
    with transaction() as conn:
        if table_exists(conn, 'companion_settings'):
            add_columns_if_missing(conn, 'companion_settings', [
                ('preferred_name', "TEXT NOT NULL DEFAULT ''"),
                ('about_user', "TEXT NOT NULL DEFAULT ''"),
            ])
    print('✅ 伴侣用户资料卡（026）字段已就绪')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '伴侣用户资料卡 - 数据库迁移'))
