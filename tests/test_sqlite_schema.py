"""SQLite schema 幂等变更助手（sqlite_schema）单元测试。"""

import sqlite3

import pytest

from backend.utils import sqlite_schema


@pytest.fixture
def db():
    conn = sqlite3.connect(':memory:')
    yield conn
    conn.close()


def _create_posts(db):
    db.execute('CREATE TABLE posts (id INTEGER PRIMARY KEY, title TEXT)')
    db.commit()


class TestTableExists:

    def test_existing_table(self, db):
        _create_posts(db)

        assert sqlite_schema.table_exists(db, 'posts') is True

    def test_missing_table(self, db):
        assert sqlite_schema.table_exists(db, 'missing') is False


class TestTableColumns:

    def test_returns_column_names(self, db):
        _create_posts(db)

        assert sqlite_schema.table_columns(db, 'posts') == {'id', 'title'}

    def test_missing_table_returns_empty_set(self, db):
        assert sqlite_schema.table_columns(db, 'missing') == set()


class TestAddColumnsIfMissing:

    def test_adds_only_missing_columns(self, db):
        _create_posts(db)

        added = sqlite_schema.add_columns_if_missing(db, 'posts', [
            ('title', 'TEXT'),
            ('slug', 'TEXT'),
            ('deleted_at', 'TIMESTAMP'),
        ])

        assert added == ['slug', 'deleted_at']
        assert sqlite_schema.table_columns(db, 'posts') == {'id', 'title', 'slug', 'deleted_at'}

    def test_is_idempotent(self, db):
        _create_posts(db)

        first = sqlite_schema.add_columns_if_missing(db, 'posts', [('slug', 'TEXT')])
        second = sqlite_schema.add_columns_if_missing(db, 'posts', [('slug', 'TEXT')])

        assert first == ['slug']
        assert second == []

    def test_new_column_is_writable(self, db):
        _create_posts(db)
        sqlite_schema.add_columns_if_missing(db, 'posts', [('deleted_at', 'TIMESTAMP')])
        db.execute('INSERT INTO posts (title, deleted_at) VALUES (?, NULL)', ('hello',))
        db.commit()

        row = db.execute('SELECT title, deleted_at FROM posts').fetchone()
        assert row == ('hello', None)

    def test_default_value_applies_to_existing_rows(self, db):
        _create_posts(db)
        db.execute("INSERT INTO posts (title) VALUES ('old')")
        db.commit()

        sqlite_schema.add_columns_if_missing(
            db, 'posts', [('access_level', "TEXT DEFAULT 'public'")]
        )

        assert db.execute('SELECT access_level FROM posts').fetchone()[0] == 'public'


class TestCreateIndexes:

    def test_creates_indexes_and_is_idempotent(self, db):
        _create_posts(db)
        statements = [
            'CREATE INDEX IF NOT EXISTS idx_posts_title ON posts(title)',
        ]

        sqlite_schema.create_indexes(db, statements)
        sqlite_schema.create_indexes(db, statements)

        indexes = {
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_posts_title'"
            )
        }
        assert indexes == {'idx_posts_title'}
