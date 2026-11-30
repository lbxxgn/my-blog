"""迁移回滚脚本与 ``python -m backend.migrations`` 入口测试。"""

import runpy
import sqlite3
import sys

import pytest

import backend.config as config
from backend.migrations import rollback_drafts, rollback_image_optimization


def _seed(path, statements):
    conn = sqlite3.connect(path)
    try:
        for statement in statements:
            conn.execute(statement)
        conn.commit()
    finally:
        conn.close()


def _table_exists(path, table):
    conn = sqlite3.connect(path)
    try:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
    finally:
        conn.close()
    return row is not None


def _index_exists(path, index):
    conn = sqlite3.connect(path)
    try:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name=?", (index,)
        ).fetchone()
    finally:
        conn.close()
    return row is not None


class TestRollbackDrafts:

    def test_drops_table_and_indexes(self, tmp_path, monkeypatch, capsys):
        db_path = tmp_path / 'drafts.db'
        _seed(str(db_path), [
            'CREATE TABLE drafts (id INTEGER PRIMARY KEY)',
            'CREATE INDEX idx_drafts_user_post ON drafts(id)',
        ])
        monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

        rollback_drafts.rollback()

        assert not _table_exists(str(db_path), 'drafts')
        assert not _index_exists(str(db_path), 'idx_drafts_user_post')
        assert 'Drafts表已回滚' in capsys.readouterr().out

    def test_is_idempotent(self, tmp_path, monkeypatch):
        db_path = tmp_path / 'empty.db'
        monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

        rollback_drafts.rollback()
        rollback_drafts.rollback()

        assert not _table_exists(str(db_path), 'drafts')

    def test_failure_is_reported_and_reraised(self, tmp_path, monkeypatch, capsys):
        db_path = tmp_path / 'broken.db'
        monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

        class _BrokenCursor:
            def execute(self, *args, **kwargs):
                raise sqlite3.OperationalError('disk I/O error')

        class _BrokenConn:
            def cursor(self):
                return _BrokenCursor()

            def commit(self):
                pass

            def rollback(self):
                pass

            def close(self):
                pass

        monkeypatch.setattr(rollback_drafts.sqlite3, 'connect',
                            lambda *a, **k: _BrokenConn())

        with pytest.raises(sqlite3.OperationalError, match='disk I/O error'):
            rollback_drafts.rollback()

        assert '回滚失败' in capsys.readouterr().out


class TestRollbackImageOptimization:

    def test_drops_table_and_indexes(self, tmp_path, monkeypatch, capsys):
        db_path = tmp_path / 'images.db'
        _seed(str(db_path), [
            'CREATE TABLE optimized_images (id INTEGER PRIMARY KEY)',
            'CREATE INDEX idx_optimized_status ON optimized_images(id)',
        ])
        monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

        rollback_image_optimization.rollback()

        assert not _table_exists(str(db_path), 'optimized_images')
        assert not _index_exists(str(db_path), 'idx_optimized_status')
        assert 'Optimized_images表已回滚' in capsys.readouterr().out

    def test_failure_is_reported_and_reraised(self, tmp_path, monkeypatch, capsys):
        db_path = tmp_path / 'broken.db'
        monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

        class _BrokenCursor:
            def execute(self, *args, **kwargs):
                raise sqlite3.OperationalError('database is locked')

        class _BrokenConn:
            def cursor(self):
                return _BrokenCursor()

            def commit(self):
                pass

            def rollback(self):
                pass

            def close(self):
                pass

        monkeypatch.setattr(rollback_image_optimization.sqlite3, 'connect',
                            lambda *a, **k: _BrokenConn())

        with pytest.raises(sqlite3.OperationalError, match='database is locked'):
            rollback_image_optimization.rollback()

        assert '回滚失败' in capsys.readouterr().out


class TestMigrationsEntrypoint:

    def test_status_argument_prints_status(self, monkeypatch, capsys):
        from backend import migrations

        monkeypatch.setattr(sys, 'argv', ['backend.migrations', 'status'])
        monkeypatch.setattr(migrations, 'print_status', lambda: print('migration status'))

        runpy.run_module('backend.migrations', run_name='__main__')

        assert 'migration status' in capsys.readouterr().out

    def test_default_runs_migrations_and_exits_zero(self, monkeypatch):
        from backend import migrations

        calls = []
        monkeypatch.setattr(sys, 'argv', ['backend.migrations'])
        monkeypatch.setattr(migrations, 'apply_migrations',
                            lambda: calls.append(True) or (1, 0, 0))

        with pytest.raises(SystemExit) as exc:
            runpy.run_module('backend.migrations', run_name='__main__')

        assert exc.value.code == 0
        assert calls == [True]

    def test_failed_migrations_exit_one(self, monkeypatch):
        from backend import migrations

        monkeypatch.setattr(sys, 'argv', ['backend.migrations'])
        monkeypatch.setattr(migrations, 'apply_migrations', lambda: (0, 0, 2))

        with pytest.raises(SystemExit) as exc:
            runpy.run_module('backend.migrations', run_name='__main__')

        assert exc.value.code == 1
