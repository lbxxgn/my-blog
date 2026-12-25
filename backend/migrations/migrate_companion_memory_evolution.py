"""伴侣记忆自进化（025）：playbook 触发条件与效用计数、关联链接、审计快照与批次回滚、KV 状态表。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import add_columns_if_missing, create_indexes, table_exists


CREATE_MEMORY_STATE_SQL = '''
CREATE TABLE IF NOT EXISTS companion_memory_state (
    user_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, key),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
)
'''

INDEX_STATEMENTS = [
    'CREATE INDEX IF NOT EXISTS idx_companion_agent_mem_style '
    'ON companion_agent_memories(user_id, category, status, helpful, harmful)',
    'CREATE INDEX IF NOT EXISTS idx_companion_agent_mem_logs_batch '
    'ON companion_agent_memory_logs(user_id, batch_id)',
]


def migrate():
    with transaction() as conn:
        if table_exists(conn, 'companion_agent_memories'):
            add_columns_if_missing(conn, 'companion_agent_memories', [
                ('condition', "TEXT NOT NULL DEFAULT ''"),
                ('helpful', 'INTEGER NOT NULL DEFAULT 0'),
                ('harmful', 'INTEGER NOT NULL DEFAULT 0'),
                ('related_ids', "TEXT NOT NULL DEFAULT '[]'"),
            ])
        if table_exists(conn, 'companion_agent_memory_logs'):
            add_columns_if_missing(conn, 'companion_agent_memory_logs', [
                ('snapshot_json', "TEXT NOT NULL DEFAULT ''"),
                ('batch_id', "TEXT NOT NULL DEFAULT ''"),
            ])
        conn.execute(CREATE_MEMORY_STATE_SQL)
        create_indexes(conn, INDEX_STATEMENTS)
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '025 伴侣记忆自进化（playbook 计数/时序替代/快照回滚/Core 状态）'))
