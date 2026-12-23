"""个人成长伴侣第二期：自由对话、引用来源、记忆事件与月度回顾。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import add_columns_if_missing


def migrate():
    with transaction() as conn:
        conn.execute('PRAGMA foreign_keys = OFF')
        add_columns_if_missing(conn, 'companion_messages', [
            ('sources_json', "TEXT NOT NULL DEFAULT '[]'"),
        ])

        history_post_column = next(
            row for row in conn.execute('PRAGMA table_info(ai_tag_history)')
            if row[1] == 'post_id'
        )
        if history_post_column[3]:
            conn.execute('''
                CREATE TABLE ai_tag_history_phase2 (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    post_id INTEGER,
                    user_id INTEGER NOT NULL,
                    prompt TEXT,
                    generated_tags TEXT,
                    model_used TEXT,
                    tokens_used INTEGER,
                    cost DECIMAL(10, 6),
                    currency TEXT DEFAULT 'USD',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                )
            ''')
            conn.execute('''
                INSERT INTO ai_tag_history_phase2
                    (id, post_id, user_id, prompt, generated_tags, model_used,
                     tokens_used, cost, currency, created_at)
                SELECT id, post_id, user_id, prompt, generated_tags, model_used,
                       tokens_used, cost, currency, created_at
                FROM ai_tag_history
            ''')
            conn.execute('DROP TABLE ai_tag_history')
            conn.execute('ALTER TABLE ai_tag_history_phase2 RENAME TO ai_tag_history')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_ai_history_post ON ai_tag_history(post_id)')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_ai_history_user ON ai_tag_history(user_id)')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_ai_history_created ON ai_tag_history(created_at DESC)')

        post_column = next(
            row for row in conn.execute('PRAGMA table_info(companion_conversations)')
            if row[1] == 'post_id'
        )
        if post_column[3]:
            conn.execute('''
                CREATE TABLE companion_conversations_phase2 (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    post_id INTEGER,
                    title TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                    FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
                )
            ''')
            conn.execute('''
                INSERT INTO companion_conversations_phase2
                    (id, user_id, post_id, title, created_at, updated_at)
                SELECT id, user_id, post_id, title, created_at, updated_at
                FROM companion_conversations
            ''')
            conn.execute('DROP TABLE companion_conversations')
            conn.execute('ALTER TABLE companion_conversations_phase2 RENAME TO companion_conversations')

        conn.execute('''
            CREATE UNIQUE INDEX IF NOT EXISTS idx_companion_conversation_post
            ON companion_conversations(user_id, post_id) WHERE post_id IS NOT NULL
        ''')
        conn.execute('''
            CREATE UNIQUE INDEX IF NOT EXISTS idx_companion_conversation_general
            ON companion_conversations(user_id) WHERE post_id IS NULL
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS companion_memory_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                memory_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (memory_id) REFERENCES companion_memories(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        ''')
        conn.execute('''
            CREATE INDEX IF NOT EXISTS idx_companion_memory_events_user
            ON companion_memory_events(user_id, created_at DESC, id DESC)
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS companion_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                period TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                content TEXT NOT NULL DEFAULT '',
                sources_json TEXT NOT NULL DEFAULT '[]',
                source_count INTEGER NOT NULL DEFAULT 0,
                model TEXT,
                tokens_used INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, period),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        ''')
        conn.execute('''
            CREATE INDEX IF NOT EXISTS idx_companion_reviews_user
            ON companion_reviews(user_id, period DESC)
        ''')
    print('✅ 个人成长伴侣第二期数据表已创建')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '个人成长伴侣第二期 - 数据库迁移'))
