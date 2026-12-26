"""旧版候选记忆清理迁移（028）与兼容性测试。"""

import sqlite3

import pytest


pytestmark = pytest.mark.integration


def test_028_migration_drops_legacy_memory_data_and_preserves_current_assertions(
        tmp_path, monkeypatch):
    import backend.config as config
    from backend.migrations.migrate_companion_legacy_cleanup import migrate
    from backend.utils.sqlite_schema import table_columns, table_exists

    db_path = tmp_path / 'legacy.db'
    conn = sqlite3.connect(db_path)
    conn.executescript('''
        CREATE TABLE users (id INTEGER PRIMARY KEY);
        CREATE TABLE posts (id INTEGER PRIMARY KEY);
        CREATE TABLE companion_hypotheses (id INTEGER PRIMARY KEY);
        CREATE TABLE companion_memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            content TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'candidate'
        );
        CREATE TABLE companion_memory_evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            memory_id INTEGER NOT NULL
        );
        CREATE TABLE companion_memory_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            memory_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            content TEXT NOT NULL
        );
        CREATE TABLE companion_post_analysis (
            user_id INTEGER NOT NULL,
            post_id INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            PRIMARY KEY (user_id, post_id)
        );
        CREATE TABLE companion_user_assertions (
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
            FOREIGN KEY (memory_id) REFERENCES companion_memories(id) ON DELETE SET NULL
        );
        CREATE INDEX idx_companion_assertions_user
            ON companion_user_assertions(user_id, status, updated_at DESC);
        CREATE UNIQUE INDEX idx_companion_assertion_confirmed_once
            ON companion_user_assertions(user_id, memory_id)
            WHERE source = 'confirmed_memory' AND memory_id IS NOT NULL;
        CREATE TABLE background_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL
        );
        INSERT INTO users (id) VALUES (1);
        INSERT INTO posts (id) VALUES (7);
        INSERT INTO companion_hypotheses (id) VALUES (9);
        INSERT INTO companion_memories (id, user_id, kind, content, status)
            VALUES (1, 1, 'preference', '旧候选线索', 'confirmed');
        INSERT INTO companion_memory_evidence (memory_id) VALUES (1);
        INSERT INTO companion_memory_events (memory_id, user_id, event_type, content)
            VALUES (1, 1, 'created', '旧候选线索');
        INSERT INTO companion_post_analysis (user_id, post_id, content_hash)
            VALUES (1, 7, 'old-hash');
        INSERT INTO companion_user_assertions (
            id, user_id, content, source, memory_id, status
        ) VALUES
            (1, 1, '旧候选确认', 'feedback', 1, 'active'),
            (2, 1, '旧候选自动确认', 'confirmed_memory', 1, 'active'),
            (3, 1, '我重视自主安排', 'chat', NULL, 'active');
        INSERT INTO background_tasks (kind) VALUES
            ('companion_extract'), ('companion_observe');
    ''')
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

    migrate()
    migrate()

    conn = sqlite3.connect(db_path)
    try:
        for table in (
            'companion_memories',
            'companion_memory_evidence',
            'companion_memory_events',
            'companion_post_analysis',
        ):
            assert not table_exists(conn, table), f'{table} 应已删除'

        columns = table_columns(conn, 'companion_user_assertions')
        assert 'memory_id' not in columns
        assert 'target_hypothesis_id' in columns
        rows = conn.execute(
            'SELECT id, content, source FROM companion_user_assertions ORDER BY id'
        ).fetchall()
        assert rows == [(3, '我重视自主安排', 'chat')]

        index_names = {
            row[1] for row in conn.execute('PRAGMA index_list(companion_user_assertions)').fetchall()
        }
        assert 'idx_companion_assertions_user' in index_names
        assert 'idx_companion_assertion_confirmed_once' not in index_names

        conn.execute(
            "INSERT INTO companion_user_assertions (user_id, content, kind, source, target_hypothesis_id) "
            "VALUES (1, '新断言', 'statement', 'manual', 9)"
        )
        conn.commit()
        new_id = conn.execute('SELECT MAX(id) FROM companion_user_assertions').fetchone()[0]
        assert new_id >= 4

        kinds = [row[0] for row in conn.execute('SELECT kind FROM background_tasks').fetchall()]
        assert kinds == ['companion_observe']
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
    finally:
        conn.close()


def test_028_migration_handles_fresh_database_without_legacy_tables(tmp_path, monkeypatch):
    import backend.config as config
    from backend.migrations.migrate_companion_legacy_cleanup import migrate

    db_path = tmp_path / 'fresh.db'
    sqlite3.connect(db_path).close()
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

    migrate()
    migrate()
    assert db_path.exists()