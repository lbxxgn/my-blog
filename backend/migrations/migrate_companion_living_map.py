"""伴侣“活着的理解地图”：相处规则、AI 误读笔记、回路/例外、长期问题、盲评与低频主动回看字段。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import add_columns_if_missing, table_exists


TABLES = [
    '''
    CREATE TABLE IF NOT EXISTS companion_interaction_rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        rule TEXT NOT NULL,
        condition TEXT NOT NULL DEFAULT '',
        source_type TEXT NOT NULL DEFAULT 'explicit',
        evidence_text TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active',
        helpful_count INTEGER NOT NULL DEFAULT 0,
        harmful_count INTEGER NOT NULL DEFAULT 0,
        priority INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_misreads (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        mistaken_frame TEXT NOT NULL,
        corrected_frame TEXT NOT NULL DEFAULT '',
        user_correction_quote TEXT NOT NULL DEFAULT '',
        condition TEXT NOT NULL DEFAULT '',
        occurrences INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL DEFAULT 'active',
        source_type TEXT NOT NULL DEFAULT 'correction',
        last_triggered_at TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_inquiry_threads (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        question TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        hypothesis_ids_json TEXT NOT NULL DEFAULT '[]',
        next_follow_up_at TEXT NOT NULL DEFAULT '',
        last_touched_at TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_nudge_topics (
        user_id INTEGER NOT NULL,
        topic_key TEXT NOT NULL,
        topic_label TEXT NOT NULL DEFAULT '',
        last_sent_at TEXT NOT NULL DEFAULT '',
        muted_until TEXT NOT NULL DEFAULT '',
        muted INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, topic_key),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    ''',
]

INDEXES = [
    'CREATE INDEX IF NOT EXISTS idx_companion_rules_user ON companion_interaction_rules(user_id, status, priority DESC, updated_at DESC)',
    'CREATE INDEX IF NOT EXISTS idx_companion_misreads_user ON companion_misreads(user_id, status, updated_at DESC)',
    'CREATE INDEX IF NOT EXISTS idx_companion_threads_user ON companion_inquiry_threads(user_id, status, updated_at DESC)',
]


def migrate():
    with transaction() as conn:
        if table_exists(conn, 'companion_settings'):
            add_columns_if_missing(conn, 'companion_settings', [
                ('proactive_enabled', 'INTEGER NOT NULL DEFAULT 1'),
                ('last_proactive_at', "TEXT NOT NULL DEFAULT ''"),
            ])
        if table_exists(conn, 'companion_messages'):
            add_columns_if_missing(conn, 'companion_messages', [
                ('kind', "TEXT NOT NULL DEFAULT 'message'"),
                ('meta_json', "TEXT NOT NULL DEFAULT '{}'"),
            ])
        if table_exists(conn, 'companion_hypotheses'):
            add_columns_if_missing(conn, 'companion_hypotheses', [
                ('hypothesis_kind', "TEXT NOT NULL DEFAULT 'pattern'"),
                ('loop_json', "TEXT NOT NULL DEFAULT '{}'"),
                ('exception_count', 'INTEGER NOT NULL DEFAULT 0'),
                ('last_exception_at', 'TEXT'),
            ])
        if table_exists(conn, 'companion_decisions'):
            add_columns_if_missing(conn, 'companion_decisions', [
                ('falsifier_signal', "TEXT NOT NULL DEFAULT ''"),
                ('prediction_confidence', 'INTEGER NOT NULL DEFAULT 50'),
                ('blind_analysis_json', "TEXT NOT NULL DEFAULT '{}'"),
                ('perspective_diff', "TEXT NOT NULL DEFAULT ''"),
            ])
        for statement in TABLES:
            conn.execute(statement)
        for statement in INDEXES:
            conn.execute(statement)
    print('✅ 伴侣理解地图（022）数据表与字段已就绪')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '伴侣理解地图 - 数据库迁移'))
