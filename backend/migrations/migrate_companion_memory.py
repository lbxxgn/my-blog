"""伴侣 Agentic 记忆（024）：跨会话记忆表、反思与变更审计日志、气泡反馈列。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import add_columns_if_missing, create_indexes, table_exists


CREATE_AGENT_MEMORIES_SQL = '''
CREATE TABLE IF NOT EXISTS companion_agent_memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    category TEXT NOT NULL DEFAULT 'fact',
    content TEXT NOT NULL,
    keywords TEXT NOT NULL DEFAULT '',
    salience INTEGER NOT NULL DEFAULT 5,
    pinned INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    superseded_by INTEGER,
    source TEXT NOT NULL DEFAULT 'chat_auto',
    conversation_id INTEGER,
    evidence_quote TEXT NOT NULL DEFAULT '',
    example_user TEXT NOT NULL DEFAULT '',
    example_reply TEXT NOT NULL DEFAULT '',
    embedding BLOB,
    embedding_model TEXT NOT NULL DEFAULT '',
    hit_count INTEGER NOT NULL DEFAULT 0,
    last_used_at TIMESTAMP,
    last_confirmed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
)
'''

CREATE_AGENT_MEMORY_LOGS_SQL = '''
CREATE TABLE IF NOT EXISTS companion_agent_memory_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    memory_id INTEGER,
    action TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'agent',
    content TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
'''

INDEX_STATEMENTS = [
    'CREATE INDEX IF NOT EXISTS idx_companion_agent_mem_user '
    'ON companion_agent_memories(user_id, status, category)',
    'CREATE INDEX IF NOT EXISTS idx_companion_agent_mem_pinned '
    'ON companion_agent_memories(user_id, pinned, updated_at DESC)',
    'CREATE INDEX IF NOT EXISTS idx_companion_agent_mem_logs_user '
    'ON companion_agent_memory_logs(user_id, id DESC)',
    'CREATE INDEX IF NOT EXISTS idx_companion_agent_mem_logs_action '
    'ON companion_agent_memory_logs(user_id, action)',
]


def migrate():
    with transaction() as conn:
        conn.execute(CREATE_AGENT_MEMORIES_SQL)
        conn.execute(CREATE_AGENT_MEMORY_LOGS_SQL)
        if table_exists(conn, 'companion_messages'):
            add_columns_if_missing(conn, 'companion_messages', [
                ('feedback', "TEXT NOT NULL DEFAULT ''"),
            ])
        create_indexes(conn, INDEX_STATEMENTS)
    print('✅ 伴侣 Agentic 记忆与反馈表结构（024）已就绪')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '伴侣 Agentic 记忆 - 数据库迁移'))
