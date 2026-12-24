"""伴侣深度理解引擎：来源过滤、用户断言、证据观察、反证假设与画像版本。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import add_columns_if_missing


TABLES = [
    '''
    CREATE TABLE IF NOT EXISTS companion_excluded_posts (
        user_id INTEGER NOT NULL,
        post_id INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, post_id),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_observation_posts (
        user_id INTEGER NOT NULL,
        post_id INTEGER NOT NULL,
        content_hash TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'done',
        source_class TEXT NOT NULL DEFAULT 'mixed',
        noise_reason TEXT NOT NULL DEFAULT '',
        importance REAL NOT NULL DEFAULT 0,
        force_include BOOLEAN NOT NULL DEFAULT 0,
        error TEXT,
        analyzed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, post_id),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_observations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        post_id INTEGER NOT NULL,
        kind TEXT NOT NULL,
        summary TEXT NOT NULL,
        quote TEXT NOT NULL,
        situation TEXT NOT NULL DEFAULT '',
        source_class TEXT NOT NULL DEFAULT 'mixed',
        weight REAL NOT NULL DEFAULT 0.8,
        observed_at TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(user_id, post_id, quote),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_hypotheses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        basis_kind TEXT NOT NULL DEFAULT 'inferred',
        dimension TEXT NOT NULL DEFAULT 'patterns',
        statement TEXT NOT NULL,
        scope_condition TEXT NOT NULL DEFAULT '',
        horizon TEXT NOT NULL DEFAULT 'stage',
        status TEXT NOT NULL DEFAULT 'candidate',
        confidence_level TEXT NOT NULL DEFAULT 'low',
        support_count INTEGER NOT NULL DEFAULT 0,
        counter_count INTEGER NOT NULL DEFAULT 0,
        independent_days INTEGER NOT NULL DEFAULT 0,
        first_observed_at TEXT,
        last_observed_at TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_hypothesis_evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hypothesis_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        post_id INTEGER NOT NULL,
        observation_id INTEGER,
        quote TEXT NOT NULL,
        situation TEXT NOT NULL DEFAULT '',
        polarity TEXT NOT NULL DEFAULT 'support',
        weight REAL NOT NULL DEFAULT 0.8,
        observed_at TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(hypothesis_id, post_id, quote, polarity),
        FOREIGN KEY (hypothesis_id) REFERENCES companion_hypotheses(id) ON DELETE CASCADE,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
        FOREIGN KEY (observation_id) REFERENCES companion_observations(id) ON DELETE SET NULL
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_user_assertions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        content TEXT NOT NULL DEFAULT '',
        suppressed_content TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL DEFAULT 'statement',
        source TEXT NOT NULL DEFAULT 'feedback',
        memory_id INTEGER,
        target_hypothesis_id INTEGER,
        reason_type TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (memory_id) REFERENCES companion_memories(id) ON DELETE SET NULL,
        FOREIGN KEY (target_hypothesis_id) REFERENCES companion_hypotheses(id) ON DELETE SET NULL
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_profile_versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        content TEXT NOT NULL,
        paragraphs_json TEXT NOT NULL DEFAULT '[]',
        change_summary_json TEXT NOT NULL DEFAULT '[]',
        sources_json TEXT NOT NULL DEFAULT '[]',
        source_signature TEXT NOT NULL DEFAULT '',
        trigger_summary TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    ''',
    '''
    CREATE TABLE IF NOT EXISTS companion_understanding_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        days INTEGER NOT NULL DEFAULT 90,
        status TEXT NOT NULL DEFAULT 'pending',
        total_posts INTEGER NOT NULL DEFAULT 0,
        processed_posts INTEGER NOT NULL DEFAULT 0,
        noise_posts INTEGER NOT NULL DEFAULT 0,
        failed_posts INTEGER NOT NULL DEFAULT 0,
        observation_count INTEGER NOT NULL DEFAULT 0,
        error TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    ''',
]

INDEXES = [
    'CREATE INDEX IF NOT EXISTS idx_companion_observations_user_date ON companion_observations(user_id, observed_at DESC, id DESC)',
    'CREATE INDEX IF NOT EXISTS idx_companion_observations_post ON companion_observations(user_id, post_id)',
    'CREATE INDEX IF NOT EXISTS idx_companion_hypotheses_user ON companion_hypotheses(user_id, status, updated_at DESC)',
    'CREATE INDEX IF NOT EXISTS idx_companion_hyp_evidence ON companion_hypothesis_evidence(hypothesis_id, polarity, observed_at DESC)',
    'CREATE INDEX IF NOT EXISTS idx_companion_assertions_user ON companion_user_assertions(user_id, status, updated_at DESC)',
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_companion_assertion_confirmed_once ON companion_user_assertions(user_id, memory_id) WHERE source = \'confirmed_memory\' AND memory_id IS NOT NULL',
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_companion_understanding_active_run ON companion_understanding_runs(user_id) WHERE status IN (\'pending\', \'running\')',
    'CREATE INDEX IF NOT EXISTS idx_companion_profile_versions_user ON companion_profile_versions(user_id, id DESC)',
]


def migrate():
    with transaction() as conn:
        add_columns_if_missing(conn, 'companion_settings', [
            ('excluded_category_ids_json', "TEXT NOT NULL DEFAULT '[]'"),
            ('excluded_tag_ids_json', "TEXT NOT NULL DEFAULT '[]'"),
        ])
        add_columns_if_missing(conn, 'companion_profile', [
            ('paragraphs_json', "TEXT NOT NULL DEFAULT '[]'"),
            ('change_summary_json', "TEXT NOT NULL DEFAULT '[]'"),
        ])
        add_columns_if_missing(conn, 'companion_conversations', [
            ('summary_text', "TEXT NOT NULL DEFAULT ''"),
            ('summary_until_id', 'INTEGER NOT NULL DEFAULT 0'),
        ])
        for statement in TABLES:
            conn.execute(statement)
        add_columns_if_missing(conn, 'companion_understanding_runs', [
            ('cursor_id', 'INTEGER NOT NULL DEFAULT 0'),
        ])
        add_columns_if_missing(conn, 'companion_hypotheses', [
            ('link_count_at_last_recalc', 'INTEGER NOT NULL DEFAULT 0'),
        ])
        for statement in INDEXES:
            conn.execute(statement)
    print('✅ 伴侣深度理解引擎数据表与字段已就绪')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '伴侣深度理解引擎 - 数据库迁移'))
