"""040 统一内容模型迁移测试：卡片废弃、旧速记保全、快照表治理与默认采集分类。"""
import importlib
import json
import os
import sqlite3
from pathlib import Path

import pytest

from backend.migrations.migrate_unify_content_model import migrate as migrate_040
from backend.models.knowledge import (
    EXTENSION_CATEGORY_NAME,
    EXTENSION_CATEGORY_SLUG,
    get_or_create_extension_category,
)


@pytest.fixture()
def legacy_db(tmp_path, monkeypatch):
    """构造一个跑完 000~039 旧迁移、带有卡片/批注/旧速记/旧草稿的‘老库’。"""
    db_file = tmp_path / 'legacy.db'
    os.environ['TESTING'] = '1'
    monkeypatch.setattr('backend.config.DATABASE_URL', f'sqlite:///{db_file}')

    import backend.config as config
    importlib.reload(config)
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_file}')

    import backend.models as models
    models.init_db()

    conn = sqlite3.connect(str(db_file))
    conn.executescript('''
        CREATE TABLE drafts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            post_id INTEGER, title TEXT NOT NULL, content TEXT NOT NULL,
            content_format TEXT DEFAULT 'html', category_id INTEGER, tags TEXT,
            is_published BOOLEAN DEFAULT 0, access_level TEXT DEFAULT 'public',
            device_info TEXT DEFAULT '', device_token TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE cards (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            title TEXT, content TEXT NOT NULL, tags TEXT, status TEXT DEFAULT 'idea',
            source TEXT DEFAULT 'web', linked_article_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE card_annotations (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, card_id INTEGER,
            source_url TEXT NOT NULL, annotation_text TEXT, xpath TEXT, color TEXT DEFAULT 'yellow',
            note TEXT, annotation_type TEXT DEFAULT 'highlight',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (card_id) REFERENCES cards(id)
        );
        CREATE TABLE journal_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, entry_date TEXT NOT NULL,
            recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, kind TEXT NOT NULL DEFAULT 'moment',
            raw_text TEXT, clean_text TEXT NOT NULL, mood TEXT DEFAULT '', energy INTEGER,
            tags_json TEXT NOT NULL DEFAULT '[]', source TEXT NOT NULL DEFAULT 'web',
            audio_path TEXT DEFAULT '', duration_sec REAL, visibility TEXT NOT NULL DEFAULT 'private',
            transcript_status TEXT NOT NULL DEFAULT 'done',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE VIRTUAL TABLE journal_fts USING fts5(content);
        CREATE TABLE IF NOT EXISTS embeddings (
            id INTEGER PRIMARY KEY, source_type TEXT NOT NULL, source_id INTEGER NOT NULL,
            model TEXT, vector BLOB, content_hash TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(source_type, source_id)
        );
        ALTER TABLE posts ADD COLUMN source_card_ids TEXT;
        ALTER TABLE posts ADD COLUMN parent_note_id INTEGER;
    ''')
    # 模拟旧 FTS 触发器与偏移索引行
    conn.execute('''
        CREATE TRIGGER legacy_card_ai AFTER INSERT ON cards BEGIN
            INSERT INTO agent_search_fts(rowid, title, body) VALUES (200000000 + NEW.id, NEW.title, NEW.content);
        END
    ''') if _table_exists(conn, 'agent_search_fts') else None

    conn.execute(
        "INSERT INTO users (id, username, password_hash, role) VALUES (1, 'admin', 'x', 'admin')"
    )
    conn.execute("INSERT INTO cards (user_id, title, content) VALUES (1, '老卡片A', '卡片正文A')")
    conn.execute("INSERT INTO cards (user_id, title, content) VALUES (1, '老卡片B', '卡片正文B')")
    conn.execute("INSERT INTO card_annotations (user_id, card_id, source_url) VALUES (1, 1, 'https://example.com/a')")
    conn.execute(
        "INSERT INTO journal_entries (user_id, entry_date, clean_text, raw_text, mood, energy, tags_json, audio_path) "
        "VALUES (1, '2025-03-04', '旧速记第一句。第二句', '旧速记第一句。第二句原文', '开心', 4, '[\"旧标签\", \"复盘\"]', 'voice1.webm')"
    )
    # 真实文章 + 对应设备未保存快照（快照应保留供恢复，且不算草稿）
    conn.execute(
        "INSERT INTO posts (title, content, is_published, type, post_type, access_level, author_id) "
        "VALUES ('已发布文章', '<p>线上正文</p>', 1, 'post', 'blog', 'public', 1)"
    )
    real_post_id = conn.execute("SELECT id FROM posts WHERE title='已发布文章'").fetchone()[0]
    conn.execute(
        "INSERT INTO drafts (user_id, post_id, title, content, device_token) VALUES (1, ?, '已发布文章', '<p>改了一半还没点保存</p>', 'dev-a')",
        (real_post_id,),
    )
    # 历史新建未落库暂存（应被转正为正式草稿）
    conn.execute(
        "INSERT INTO drafts (user_id, post_id, title, content, device_token, tags) VALUES (1, NULL, '昨晚没写完的草稿', '<p>草稿内容</p>', 'dev-b', '[\"草稿标签\"]')"
    )
    # 孤儿快照与过期快照
    conn.execute(
        "INSERT INTO drafts (user_id, post_id, title, content, device_token) VALUES (1, 99999, '孤儿', '孤儿', 'dev-c')"
    )
    conn.execute(
        "INSERT INTO drafts (user_id, post_id, title, content, device_token, updated_at) "
        "VALUES (1, ?, '过期快照', '旧', 'dev-d', datetime('now', '-40 days'))",
        (real_post_id,),
    )
    # 异常组合与旧「快速记事」分类
    conn.execute(
        "INSERT INTO categories (name, space) VALUES ('快速记事', 'blog')"
    )
    qc_id = conn.execute("SELECT id FROM categories WHERE name='快速记事'").fetchone()[0]
    conn.execute(
        "INSERT INTO posts (title, content, is_published, type, post_type, access_level, category_id, author_id) "
        "VALUES ('挂在快速记事下的随记', '<p>x</p>', 1, 'note', 'blog', 'private', ?, 1)",
        (qc_id,),
    )
    conn.execute(
        "INSERT INTO posts (title, content, is_published, type, post_type, access_level, author_id) "
        "VALUES ('非法knowledge+note', 'x', 1, 'note', 'knowledge', 'private', 1)"
    )
    if _table_exists(conn, 'embeddings'):
        conn.execute("INSERT INTO embeddings (source_type, source_id, model) VALUES ('card', 1, 'm')")
        conn.execute("INSERT INTO embeddings (source_type, source_id, model) VALUES ('journal', 1, 'm')")
    conn.commit()
    conn.close()

    yield str(db_file), real_post_id


def _table_exists(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def test_migration_040_cleans_legacy_and_preserves_notes_and_snapshots(legacy_db):
    db_path, real_post_id = legacy_db
    assert migrate_040() is True
    assert migrate_040() is True  # 连续两次幂等

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        for gone in ('cards', 'card_annotations', 'journal_entries', 'journal_fts'):
            assert gone not in tables, f'{gone} 表未删除'
        assert 'drafts' in tables, 'drafts 自动保存快照表应保留'

        # journal_entries 无损转入私密随记（不重复）
        notes = conn.execute(
            "SELECT * FROM posts WHERE type='note' AND post_type='blog' AND json_extract(metadata, '$.migrated_journal_id') IS NOT NULL"
        ).fetchall()
        assert len(notes) == 1
        note = dict(notes[0])
        assert note['access_level'] == 'private'
        assert note['is_published'] == 1
        assert '旧速记第一句' in note['title']
        meta = json.loads(note['metadata'])
        assert meta['mood'] == '开心' and meta['energy'] == 4 and meta['audio_path'] == 'voice1.webm'
        tag_names = [r[0] for r in conn.execute(
            "SELECT t.name FROM tags t JOIN post_tags pt ON t.id=pt.tag_id WHERE pt.post_id=?",
            (note['id'],),
        ).fetchall()]
        assert {'旧标签', '复盘'} <= set(tag_names)

        # 新建暂存转正为正式草稿（用户可见 is_published=0），drafts 表只剩那 1 条有效设备快照
        promoted = conn.execute(
            "SELECT * FROM posts WHERE title='昨晚没写完的草稿'"
        ).fetchone()
        assert promoted is not None and promoted['is_published'] == 0
        drafts_left = conn.execute('SELECT * FROM drafts').fetchall()
        assert len(drafts_left) == 1
        assert drafts_left[0]['post_id'] == real_post_id
        assert '改了一半还没点保存' in drafts_left[0]['content']
        # 已发布线上正文未被自动保存快照悄悄覆盖
        assert conn.execute('SELECT content FROM posts WHERE id=?', (real_post_id,)).fetchone()[0] == '<p>线上正文</p>'

        # 列与组合
        post_cols = {r[1] for r in conn.execute('PRAGMA table_info(posts)').fetchall()}
        assert 'source_url' in post_cols
        assert 'source_card_ids' not in post_cols and 'parent_note_id' not in post_cols
        assert conn.execute("SELECT type FROM posts WHERE title='非法knowledge+note'").fetchone()[0] == 'post'
        # 「快速记事」空分类删除，但其下的随记保留且 category_id=NULL
        assert conn.execute("SELECT 1 FROM categories WHERE name='快速记事'").fetchone() is None
        qn = conn.execute("SELECT category_id, type FROM posts WHERE title='挂在快速记事下的随记'").fetchone()
        assert qn[0] is None and qn[1] == 'note'

        # 向量与触发器
        assert conn.execute('SELECT COUNT(*) FROM embeddings').fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' AND tbl_name IN ('cards','card_annotations','journal_entries')").fetchone()[0] == 0
        if _table_exists(conn, 'agent_search_fts'):
            assert conn.execute('SELECT COUNT(*) FROM agent_search_fts WHERE rowid >= 100000000').fetchone()[0] == 0
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []

        # 默认采集分类
        ext = conn.execute("SELECT * FROM categories WHERE slug=?", (EXTENSION_CATEGORY_SLUG,)).fetchone()
        assert ext is not None and ext['space'] == 'knowledge' and ext['name'] == EXTENSION_CATEGORY_NAME
    finally:
        conn.close()

    # 备份文件生成在数据库同级 backups 下
    backups = list(Path(db_path).parent.glob('backups/pre_unify_content_*.db'))
    assert len(backups) == 1


def test_extension_category_avoids_blog_same_name_and_survives_rename(temp_db, monkeypatch):
    monkeypatch.setattr('backend.config.DATABASE_URL', f'sqlite:///{temp_db}')
    import backend.config as config
    importlib.reload(config)
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{temp_db}')

    from backend.models.categories import create_category
    # 清掉迁移预建的同名分类，模拟老库博客空间先占了同名分类的场景
    conn = sqlite3.connect(temp_db)
    conn.execute("DELETE FROM categories WHERE slug = ?", (EXTENSION_CATEGORY_SLUG,))
    conn.execute("DELETE FROM site_settings WHERE key = 'kb_extension_category_id'")
    conn.commit()
    conn.close()

    blog_cat_id = create_category(EXTENSION_CATEGORY_NAME)
    assert blog_cat_id is not None

    cat = get_or_create_extension_category()
    assert cat['space'] == 'knowledge'
    assert cat['id'] != blog_cat_id
    assert cat['slug'] == EXTENSION_CATEGORY_SLUG

    # 改名后仍按 slug 找回同一分类
    conn = sqlite3.connect(temp_db)
    conn.execute("UPDATE categories SET name = '我改名的收藏夹' WHERE id = ?", (cat['id'],))
    conn.commit()
    conn.close()

    again = get_or_create_extension_category()
    assert again['id'] == cat['id'] and again['name'] == '我改名的收藏夹'
