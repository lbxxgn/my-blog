"""智能体自主性与协作闭环扩展（038）：

1. agent_reminders 增加周期重复规则（repeat_type / repeat_weekdays / last_sent_at）；
2. companion_conversations 增加归档标记（is_archived），支持同用户多个自由对话话题；
3. 新增 agent_scheduled_tasks（自然语言自定义周期任务）与 agent_confirmations（敏感操作一次性确认令牌）；
4. 在已有 agent_search_fts（若当前 SQLite 支持 FTS5）上补 card_annotations 批注索引与同步触发器，
   沿用原表分词器（trigram 或 unicode61），不重建已有索引。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.migrations.migrate_agent_search_fts import TRIGGERS as _M036_TRIGGERS
from backend.utils.sqlite_schema import add_columns_if_missing, create_indexes, table_exists

ANNOTATION_OFFSET = 300_000_000

_ANNOTATION_TRIGGERS = [
    (event, body) for table, event, body in _M036_TRIGGERS if table == 'card_annotations'
]


def migrate():
    with transaction() as conn:
        if table_exists(conn, 'agent_reminders'):
            add_columns_if_missing(conn, 'agent_reminders', [
                ('repeat_type', "TEXT NOT NULL DEFAULT 'none'"),
                ('repeat_weekdays', "TEXT NOT NULL DEFAULT '[]'"),
                ('last_sent_at', "TEXT NOT NULL DEFAULT ''"),
            ])
        if table_exists(conn, 'companion_conversations'):
            add_columns_if_missing(conn, 'companion_conversations', [
                ('is_archived', 'INTEGER NOT NULL DEFAULT 0'),
            ])
            # 019 限制了每个用户最多一个 post_id IS NULL 自由对话；多话题改造改为普通非唯一索引。
            # 单篇文章对话的唯一索引 idx_companion_conversation_post (WHERE post_id IS NOT NULL) 保持不动。
            conn.execute('DROP INDEX IF EXISTS idx_companion_conversation_general')

        conn.execute('''
            CREATE TABLE IF NOT EXISTS agent_scheduled_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                prompt TEXT NOT NULL,
                repeat_type TEXT NOT NULL DEFAULT 'daily',
                time_of_day TEXT NOT NULL DEFAULT '09:00',
                weekdays_json TEXT NOT NULL DEFAULT '[]',
                push_enabled INTEGER NOT NULL DEFAULT 1,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_run_at TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS agent_confirmations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                target_id INTEGER NOT NULL,
                token TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                expires_at TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                consumed_at TEXT,
                UNIQUE(user_id, token)
            )
        ''')
        create_indexes(conn, [
            'CREATE INDEX IF NOT EXISTS idx_agent_scheduled_tasks_user_enabled ON agent_scheduled_tasks(user_id, enabled)',
            'CREATE INDEX IF NOT EXISTS idx_agent_confirmations_user_status ON agent_confirmations(user_id, status)',
            'CREATE INDEX IF NOT EXISTS idx_companion_conversations_general ON companion_conversations(user_id, post_id, is_archived)',
        ])

        fts_row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='agent_search_fts'"
        ).fetchone()
        for event, _body in _ANNOTATION_TRIGGERS:
            conn.execute(f'DROP TRIGGER IF EXISTS trg_agent_fts_card_annotations_{event.lower()}')
        if fts_row and table_exists(conn, 'card_annotations'):
            for event, body in _ANNOTATION_TRIGGERS:
                conn.execute(
                    f'CREATE TRIGGER trg_agent_fts_card_annotations_{event.lower()} '
                    f'AFTER {event} ON card_annotations BEGIN {body} END'
                )
            conn.execute(
                'DELETE FROM agent_search_fts WHERE rowid >= 300000000 AND rowid < 400000000'
            )
            conn.execute(
                "INSERT INTO agent_search_fts(rowid, title, body) "
                "SELECT 300000000 + id, COALESCE(source_url,''), "
                "COALESCE(annotation_text,'') || ' ' || COALESCE(note,'') FROM card_annotations"
            )

    print('✅ 038 智能体自主性扩展（周期任务/周期提醒/确认令牌/多会话归档/批注检索索引）迁移完成')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '智能体自主性扩展（038）- 数据库迁移'))
