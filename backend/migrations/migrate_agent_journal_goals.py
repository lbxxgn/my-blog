"""个人智能体事件流与目标（035）：journal_entries 日常事件流（含 FTS）与 goals 目标表。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction

TABLES = [
    '''
    CREATE TABLE IF NOT EXISTS journal_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        entry_date TEXT NOT NULL,
        recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        kind TEXT NOT NULL DEFAULT 'moment',
        raw_text TEXT,
        clean_text TEXT NOT NULL,
        mood TEXT DEFAULT '',
        energy INTEGER,
        tags_json TEXT NOT NULL DEFAULT '[]',
        source TEXT NOT NULL DEFAULT 'web',
        audio_path TEXT DEFAULT '',
        duration_sec REAL,
        visibility TEXT NOT NULL DEFAULT 'private',
        transcript_status TEXT NOT NULL DEFAULT 'done',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''',
    '''
    CREATE INDEX IF NOT EXISTS idx_journal_user_date
        ON journal_entries(user_id, entry_date DESC, id DESC)
    ''',
    '''
    CREATE VIRTUAL TABLE IF NOT EXISTS journal_fts USING fts5(
        content
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS goals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        horizon TEXT NOT NULL DEFAULT 'quarter',
        status TEXT NOT NULL DEFAULT 'active',
        metric TEXT DEFAULT '',
        target_value REAL,
        current_value REAL DEFAULT 0,
        start_at TEXT,
        end_at TEXT,
        notes_json TEXT NOT NULL DEFAULT '[]',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''',
    '''
    CREATE INDEX IF NOT EXISTS idx_goals_user_status
        ON goals(user_id, status, updated_at DESC)
    ''',
]


def migrate():
    with transaction() as conn:
        for statement in TABLES:
            conn.execute(statement)
    print('✅ 个人智能体事件流与目标（035）数据表已就绪')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '个人智能体事件流与目标 - 数据库迁移'))
