# -*- coding: utf-8 -*-
"""版本化迁移运行器测试（backend/migrations/__init__.py）"""
import importlib
import os
import sqlite3
import tempfile
import uuid

import pytest
from pathlib import Path


import backend.config as config


@pytest.fixture()
def migration_db():
    """提供一个带完整初始 schema 的临时数据库，并让 config 指向它"""
    os.environ['TESTING'] = '1'
    db_path = tempfile.gettempdir() + f'/test_migrations_{uuid.uuid4().hex}.db'
    original_env = os.environ.get('DATABASE_URL')

    os.environ['DATABASE_URL'] = f'sqlite:///{db_path}'
    importlib.reload(config)
    import backend.models as models

    models.init_db()

    yield db_path

    # 恢复原配置
    if original_env is not None:
        os.environ['DATABASE_URL'] = original_env
    else:
        os.environ.pop('DATABASE_URL', None)
    importlib.reload(config)
    if os.path.exists(db_path):
        os.remove(db_path)


def _applied_versions(db_path):
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute('SELECT version FROM schema_migrations ORDER BY version').fetchall()
        return [r[0] for r in rows]
    finally:
        conn.close()


def test_schema_migrations_table_created_by_init_db(migration_db):
    """init_db 应创建迁移版本表"""
    conn = sqlite3.connect(migration_db)
    try:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        assert row is not None
    finally:
        conn.close()


def test_apply_migrations_marks_all_applied(migration_db):
    """首次运行应用全部迁移并记录版本"""
    from backend.migrations import MIGRATIONS, apply_migrations

    done, skipped, failed = apply_migrations(verbose=False)

    assert failed == []
    assert done == len(MIGRATIONS)
    assert skipped == 0
    assert _applied_versions(migration_db) == sorted(v for v, *_ in MIGRATIONS)


def test_apply_migrations_is_idempotent(migration_db):
    """重复运行不再应用任何迁移（版本表生效）"""
    from backend.migrations import MIGRATIONS, apply_migrations

    apply_migrations(verbose=False)
    done, skipped, failed = apply_migrations(verbose=False)

    assert failed == []
    assert done == 0
    assert skipped == len(MIGRATIONS)


def test_db_and_migrations_create_missing_parent_dirs(tmp_path, monkeypatch):
    """全新克隆没有 db/ 目录时，直接连接与迁移也应自动创建父目录"""
    from pathlib import Path
    from backend.migrations import apply_migrations
    from backend.models.db import get_db_connection

    target = Path(tmp_path) / 'fresh' / 'nested' / 'simple_blog.db'
    conn = get_db_connection(str(target))
    conn.close()
    assert target.exists()

    target.unlink()
    for sidecar in target.parent.glob(target.name + '-*'):
        sidecar.unlink()
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{target}')
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{target}')

    done, skipped, failed = apply_migrations(verbose=False)
    assert failed == []
    assert done > 0
    assert target.exists()

# ---------------------------------------------------------------------------
# 基线合并（squash 000~041 -> 000_baseline）专项契约测试
# ---------------------------------------------------------------------------


def test_fresh_empty_db_apply_baseline_directly_without_init_db(tmp_path, monkeypatch):
    """全新纯空库不预先 init_db，apply_migrations 一次建立终态 schema 与初始种子。"""
    import json
    from pathlib import Path
    from tests.schema_snapshot_utils import dump_schema

    db_file = tmp_path / 'brand_new.db'
    monkeypatch.setenv('TESTING', '1')
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_file}')

    from backend.migrations import MIGRATIONS, apply_migrations, pending_versions

    done, skipped, failed = apply_migrations(verbose=False)
    assert (done, skipped, failed) == (len(MIGRATIONS), 0, [])
    assert pending_versions() == []

    snap_path = Path(__file__).resolve().parents[1] / 'schema_snapshot.json'
    expected = json.loads(snap_path.read_text(encoding='utf-8'))
    assert dump_schema(str(db_file)) == expected

    conn = sqlite3.connect(str(db_file))
    try:
        assert conn.execute('SELECT COUNT(*) FROM ai_providers').fetchone()[0] >= 1
        assert conn.execute('SELECT COUNT(*) FROM ai_models').fetchone()[0] >= 1
        slug = conn.execute("SELECT slug FROM categories WHERE name = '资料卡片（外部收藏素材）'").fetchone()[0]
        assert slug == 'external-collections'
    finally:
        conn.close()


def test_completed_legacy_041_db_skips_baseline_without_touching_file(migration_db):
    """已跑完 041 的旧库 schema_migrations 已有 000_baseline：直接跳过，不执行基线 DDL、不改数据。"""
    import hashlib
    from unittest.mock import patch

    conn = sqlite3.connect(migration_db)
    legacy_versions = [
        '000_baseline', '001_multiauthor', '018_companion', '039_agent_vision_copilot',
        '040_unify_content_model', '041_ai_model_temperature',
    ]
    for v in legacy_versions:
        conn.execute('INSERT OR IGNORE INTO schema_migrations (version) VALUES (?)', (v,))
    conn.execute("INSERT INTO categories (name, space) VALUES ('老库保留分类', 'blog')")
    conn.commit()
    conn.close()

    before_sha = hashlib.sha256(Path(migration_db).read_bytes()).hexdigest()
    from backend.migrations import apply_migrations
    from backend.migrations import migrate_baseline

    with patch.object(migrate_baseline, 'migrate', side_effect=AssertionError('不应执行基线')):
        done, skipped, failed = apply_migrations(verbose=False)

    assert (done, skipped, failed) == (0, 1, [])
    after_sha = hashlib.sha256(Path(migration_db).read_bytes()).hexdigest()
    assert before_sha == after_sha
    conn = sqlite3.connect(migration_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM categories WHERE name = '老库保留分类'").fetchone()[0] == 1
    finally:
        conn.close()


def test_partial_legacy_chain_missing_041_is_rejected_without_writing(migration_db):
    """有旧迁移记录但缺 041 的半成品库：拒绝静默跳过、文件不被写入破坏、pending 提示基线未就绪。"""
    import hashlib
    from backend.migrations import apply_migrations, pending_versions

    conn = sqlite3.connect(migration_db)
    for v in ('000_baseline', '001_multiauthor', '039_agent_vision_copilot', '040_unify_content_model'):
        conn.execute('INSERT OR IGNORE INTO schema_migrations (version) VALUES (?)', (v,))
    conn.commit()
    conn.close()

    before_sha = hashlib.sha256(Path(migration_db).read_bytes()).hexdigest()
    done, skipped, failed = apply_migrations(verbose=False)

    assert done == 0
    assert failed and '041_ai_model_temperature' in failed[0][1]
    assert hashlib.sha256(Path(migration_db).read_bytes()).hexdigest() == before_sha
    assert '000_baseline' in pending_versions()


def test_nonterminal_untracked_posts_table_is_rejected(tmp_path, monkeypatch):
    """无迁移记录但存在缺终态列的旧 posts 表：拒绝盲目套用 IF NOT EXISTS 基线。"""
    db_file = tmp_path / 'untracked_old.db'
    conn = sqlite3.connect(str(db_file))
    conn.execute('CREATE TABLE posts (id INTEGER PRIMARY KEY, title TEXT)')
    conn.commit()
    conn.close()

    monkeypatch.setenv('TESTING', '1')
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_file}')
    from backend.migrations import apply_migrations

    done, skipped, failed = apply_migrations(verbose=False)
    assert done == 0 and failed
    conn = sqlite3.connect(str(db_file))
    try:
        assert 'source_url' not in {r[1] for r in conn.execute('PRAGMA table_info(posts)').fetchall()}
    finally:
        conn.close()


def test_new_migration_appended_after_baseline_runs_on_legacy_db(migration_db, tmp_path):
    """基线之后新增的迁移（如 042_xxx）在正常老库上照常执行并记入 schema_migrations。"""
    from backend.migrations import MIGRATIONS, apply_migrations, pending_versions

    conn = sqlite3.connect(migration_db)
    for v in ('000_baseline', '001_multiauthor', '041_ai_model_temperature'):
        conn.execute('INSERT OR IGNORE INTO schema_migrations (version) VALUES (?)', (v,))
    conn.commit()
    conn.close()

    fake_mod = tmp_path / 'fake_m042_module.py'
    fake_mod.write_text('def migrate():\n    return True\n', encoding='utf-8')
    import sys
    sys.path.insert(0, str(tmp_path))
    try:
        MIGRATIONS.append(('042_test_add', '测试追加迁移', 'fake_m042_module', 'migrate'))
        assert '042_test_add' in pending_versions()
        done, skipped, failed = apply_migrations(verbose=False)
        assert (done, skipped, failed) == (1, 1, [])
        assert pending_versions() == []
        assert '042_test_add' in _applied_versions(migration_db)
    finally:
        MIGRATIONS.pop()
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))
        sys.modules.pop('fake_m042_module', None)
