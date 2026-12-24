"""个人成长伴侣第三期：完整自我画像与决策卡片闭环。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction


STATEMENTS = [
    '''
    CREATE TABLE IF NOT EXISTS companion_profile (
        user_id INTEGER PRIMARY KEY,
        status TEXT NOT NULL DEFAULT 'empty',
        content TEXT NOT NULL DEFAULT '',
        sources_json TEXT NOT NULL DEFAULT '[]',
        source_count INTEGER NOT NULL DEFAULT 0,
        decision_count INTEGER NOT NULL DEFAULT 0,
        source_signature TEXT NOT NULL DEFAULT '',
        is_stale BOOLEAN NOT NULL DEFAULT 1,
        model TEXT,
        tokens_used INTEGER NOT NULL DEFAULT 0,
        error TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_decisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        situation TEXT NOT NULL,
        options_json TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL DEFAULT 'exploring',
        analysis_json TEXT NOT NULL DEFAULT '{}',
        sources_json TEXT NOT NULL DEFAULT '[]',
        final_choice TEXT NOT NULL DEFAULT '',
        choice_reason TEXT NOT NULL DEFAULT '',
        expected_outcome TEXT NOT NULL DEFAULT '',
        risks TEXT NOT NULL DEFAULT '',
        review_at TEXT NOT NULL DEFAULT '',
        outcome TEXT NOT NULL DEFAULT '',
        outcome_reflection TEXT NOT NULL DEFAULT '',
        outcome_insight TEXT NOT NULL DEFAULT '',
        review_error TEXT,
        reviewed_at TIMESTAMP,
        model TEXT,
        tokens_used INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE INDEX IF NOT EXISTS idx_companion_decisions_user
    ON companion_decisions(user_id, status, updated_at DESC, id DESC)
    ''',
    '''
    CREATE INDEX IF NOT EXISTS idx_companion_decisions_review
    ON companion_decisions(user_id, review_at)
    WHERE status = 'decided' AND review_at != ''
    ''',
]


def migrate():
    with transaction() as conn:
        for statement in STATEMENTS:
            conn.execute(statement)
    print('✅ 个人成长伴侣第三期数据表已创建')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '个人成长伴侣第三期 - 数据库迁移'))
