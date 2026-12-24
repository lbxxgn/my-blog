"""个人成长伴侣：私密设置、可纠正记忆、原文证据与单篇记录对话。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction


STATEMENTS = [
    '''
    CREATE TABLE IF NOT EXISTS companion_settings (
        user_id INTEGER PRIMARY KEY,
        enabled BOOLEAN NOT NULL DEFAULT 0,
        include_private BOOLEAN NOT NULL DEFAULT 0,
        include_unpublished BOOLEAN NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        kind TEXT NOT NULL,
        content TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'candidate',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_memory_evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_id INTEGER NOT NULL,
        post_id INTEGER NOT NULL,
        quote TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (memory_id) REFERENCES companion_memories(id) ON DELETE CASCADE,
        FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
        UNIQUE(memory_id, post_id, quote)
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_post_analysis (
        user_id INTEGER NOT NULL,
        post_id INTEGER NOT NULL,
        content_hash TEXT NOT NULL,
        analyzed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, post_id),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_conversations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        post_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
        UNIQUE(user_id, post_id)
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id INTEGER NOT NULL,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (conversation_id) REFERENCES companion_conversations(id) ON DELETE CASCADE
    )
    ''',
    'CREATE INDEX IF NOT EXISTS idx_companion_memories_user ON companion_memories(user_id, status, updated_at DESC)',
    'CREATE INDEX IF NOT EXISTS idx_companion_evidence_memory ON companion_memory_evidence(memory_id)',
    'CREATE INDEX IF NOT EXISTS idx_companion_messages_conversation ON companion_messages(conversation_id, id)',
]


def migrate():
    with transaction() as conn:
        for statement in STATEMENTS:
            conn.execute(statement)
    print('✅ 个人成长伴侣数据表已创建')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '个人成长伴侣 - 数据库迁移'))
