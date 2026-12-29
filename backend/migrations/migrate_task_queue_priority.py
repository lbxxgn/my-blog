"""后台任务队列：priority 优先级列与领取索引（配合 running 租约超时回收）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import add_columns_if_missing

INDEX_SQL = (
    'CREATE INDEX IF NOT EXISTS idx_background_tasks_claim '
    'ON background_tasks(status, priority DESC, run_after, id)'
)


def migrate():
    with transaction() as conn:
        add_columns_if_missing(conn, 'background_tasks', [
            ('priority', 'INTEGER NOT NULL DEFAULT 5'),
        ])
        conn.execute(INDEX_SQL)
    print('✅ background_tasks priority 列与领取索引已就绪')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '后台任务队列优先级 - 数据库迁移'))
