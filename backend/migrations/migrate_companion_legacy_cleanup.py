"""清理旧版候选记忆（028）：移除旧候选线索链路残留的表、列与队列任务。

只删除派生记忆数据，不触碰帖子、资料卡、长期记忆（companion_agent_*）与对话。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import table_columns, table_exists


ASSERTIONS_TABLE = '''
CREATE TABLE companion_user_assertions_clean (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    suppressed_content TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'statement',
    source TEXT NOT NULL DEFAULT 'feedback',
    target_hypothesis_id INTEGER,
    reason_type TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (target_hypothesis_id) REFERENCES companion_hypotheses(id) ON DELETE SET NULL
)
'''


def _clean_assertions(conn):
    if not table_exists(conn, 'companion_user_assertions'):
        return
    columns = table_columns(conn, 'companion_user_assertions')
    if 'memory_id' not in columns:
        conn.execute(
            "DELETE FROM companion_user_assertions WHERE source = 'confirmed_memory'"
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_companion_assertions_user '
            'ON companion_user_assertions(user_id, status, updated_at DESC)'
        )
        return

    # 旧版候选线索派生的断言不再保留；其余直接表达、纠正与假设反馈继续保留。
    conn.execute('DROP INDEX IF EXISTS idx_companion_assertion_confirmed_once')
    conn.execute('DROP INDEX IF EXISTS idx_companion_assertions_user')
    conn.execute('ALTER TABLE companion_user_assertions RENAME TO companion_user_assertions_legacy')
    conn.execute(ASSERTIONS_TABLE)
    conn.execute(
        '''
        INSERT INTO companion_user_assertions_clean (
            id, user_id, content, suppressed_content, kind, source,
            target_hypothesis_id, reason_type, status, created_at, updated_at
        )
        SELECT id, user_id, content, suppressed_content, kind, source,
               target_hypothesis_id, reason_type, status, created_at, updated_at
        FROM companion_user_assertions_legacy
        WHERE memory_id IS NULL AND source != 'confirmed_memory'
        '''
    )
    conn.execute('DROP TABLE companion_user_assertions_legacy')
    conn.execute('ALTER TABLE companion_user_assertions_clean RENAME TO companion_user_assertions')
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_companion_assertions_user '
        'ON companion_user_assertions(user_id, status, updated_at DESC)'
    )


def migrate():
    with transaction() as conn:
        # 迁移连接默认关闭外键检查；这里确保重建断言表和删除旧父表不被旧 FK 阻塞。
        conn.execute('PRAGMA foreign_keys = OFF')

        _clean_assertions(conn)

        for index in (
            'idx_companion_assertion_confirmed_once',
            'idx_companion_memory_events_user',
            'idx_companion_evidence_memory',
            'idx_companion_memories_user',
        ):
            conn.execute(f'DROP INDEX IF EXISTS {index}')

        for table in (
            'companion_memory_events',
            'companion_memory_evidence',
            'companion_memories',
            'companion_post_analysis',
        ):
            conn.execute(f'DROP TABLE IF EXISTS {table}')

        if table_exists(conn, 'background_tasks'):
            conn.execute("DELETE FROM background_tasks WHERE kind = 'companion_extract'")

    print('✅ 旧版候选记忆（028）已清理')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '清理旧版候选记忆 - 数据库迁移'))