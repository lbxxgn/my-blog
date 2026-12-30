"""迁移 040：统一内容概念模型（文章 / 日常随记 / 知识库文档），废弃卡片体系。

职责：
1. 事前自动备份（仅当存在真实历史遗留数据时）：SQLite 在线备份 + 卡片冷备 JSON，落在数据库同级 backups/ 目录。
2. 将早期 journal_entries 日常速记无损迁移进 posts（type='note', post_type='blog', access_level='private'），
   写 metadata.migrated_journal_id 防重标记，保留心情、精力、标签、原始转写与音频字段。
3. 清理 drafts（内部自动保存快照表，表保留）中的历史新建暂存（post_id IS NULL）：
   先把它们转正为 posts 中用户可见的草稿行，再清掉该行快照；同时清理孤儿快照与 30 天前旧快照。
4. 删除 card_annotations、cards、journal_entries、journal_fts 表及相关触发器，清理 agent_search_fts 偏移行
   以及 embeddings 中的 card/journal 向量、pending 队列残留任务。
5. posts 列收敛：新增 source_url；SQLite >= 3.35 物理删除死列 source_card_ids、parent_note_id，
   更低版本仅删除索引并保留不再读写的历史空列（避免重建 posts 主表风险）；categories.slug 去重并建知识库内部分唯一索引。
   全部 SQL 保持兼容旧版 SQLite（不使用 UPSERT ON CONFLICT DO UPDATE 等 >= 3.24 专属语法）。
6. 规整 posts (post_type, type) 合法组合；清理旧的「快速记事」博客自动分类（仅清空分类，不删其下普通文章）；
   创建知识库默认采集分类「资料卡片（外部收藏素材）」（slug=external-collections）。
"""
import html
import json
import logging
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import db_path, run_cli, transaction
from backend.utils.sqlite_schema import add_columns_if_missing, table_exists, table_columns
from backend.utils.text import auto_title

logger = logging.getLogger(__name__)

VERSION = '040_unify_content_model'
EXTENSION_CATEGORY_SLUG = 'external-collections'
EXTENSION_CATEGORY_NAME = '资料卡片（外部收藏素材）'
EXTENSION_CATEGORY_SETTING_KEY = 'kb_extension_category_id'
JOURNAL_ROWID_OFFSET = 100_000_000


def _has_legacy_data(conn):
    """是否存在需要文件级兜底的历史遗留数据（全新安装没有旧数据时不产生多余备份文件）。"""
    for table in ('cards', 'card_annotations'):
        if table_exists(conn, table):
            row = conn.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone()
            if row:
                return True
    if table_exists(conn, 'journal_entries'):
        if conn.execute('SELECT 1 FROM journal_entries LIMIT 1').fetchone():
            return True
    if table_exists(conn, 'drafts') and 'post_id' in table_columns(conn, 'drafts'):
        if conn.execute('SELECT 1 FROM drafts WHERE post_id IS NULL LIMIT 1').fetchone():
            return True
    return False


def _backup_dir():
    custom = os.environ.get('MIGRATION_BACKUP_DIR', '').strip()
    if custom:
        return Path(custom)
    return db_path().resolve().parent / 'backups'


def _precheck_and_backup():
    """在开启迁移写事务之前完成冷备，避免源库写锁阻塞 sqlite3 backup API。"""
    target = db_path().resolve()
    if not target.exists():
        return None
    src = sqlite3.connect(str(target))
    try:
        has_legacy = _has_legacy_data(src)
        has_card_rows = False
        cards_rows = []
        annotations_rows = []
        for table, bucket in (('cards', cards_rows), ('card_annotations', annotations_rows)):
            if table_exists(src, table):
                cur = src.execute(f'SELECT * FROM {table}')
                cols = [d[0] for d in cur.description]
                for r in cur.fetchall():
                    bucket.append(dict(zip(cols, r)))
        has_card_rows = bool(cards_rows or annotations_rows)
    finally:
        src.close()

    if not has_legacy and not has_card_rows:
        return None

    backup_dir = _backup_dir()
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')

    # 1) 整库在线备份
    db_backup = backup_dir / f'pre_unify_content_{stamp}.db'
    dst = sqlite3.connect(str(db_backup))
    try:
        src = sqlite3.connect(str(target))
        try:
            src.backup(dst)
        finally:
            src.close()
    finally:
        dst.close()

    # 2) 卡片冷备 JSON（纯文件兜底，业务代码永不读取）
    payload = {
        'created_at': datetime.now().isoformat(),
        'cards': cards_rows,
        'card_annotations': annotations_rows,
    }
    (backup_dir / f'legacy_cards_backup_{stamp}.json').write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    return str(db_backup)


def _build_note_html(text):
    parts = []
    for line in str(text or '').replace('\r', '').split('\n'):
        s = line.rstrip()
        parts.append(f'<p>{html.escape(s)}</p>' if s.strip() else '<p><br></p>')
    while parts and parts[0] == '<p><br></p>':
        parts.pop(0)
    while parts and parts[-1] == '<p><br></p>':
        parts.pop()
    return ''.join(parts) or '<p><br></p>'


def _set_post_tags_sql(conn, post_id, tag_names):
    """在同一连接内写标签关联（避免嵌套连接造成 SQLite 写锁冲突）。"""
    conn.execute('DELETE FROM post_tags WHERE post_id = ?', (post_id,))
    seen = []
    for raw in tag_names or []:
        name = str(raw or '').strip().lstrip('#')[:32]
        if not name or name in seen:
            continue
        seen.append(name)
        row = conn.execute('SELECT id FROM tags WHERE name = ?', (name,)).fetchone()
        if row:
            tag_id = row[0]
        else:
            try:
                cur = conn.execute('INSERT INTO tags (name) VALUES (?)', (name,))
                tag_id = cur.lastrowid
            except sqlite3.IntegrityError:
                tag_row = conn.execute('SELECT id FROM tags WHERE name = ?', (name,)).fetchone()
                tag_id = tag_row[0] if tag_row else None
        if tag_id:
            conn.execute(
                'INSERT INTO post_tags (post_id, tag_id) VALUES (?, ?)',
                (post_id, tag_id),
            )


def _parse_tags_json(raw):
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except (TypeError, ValueError):
        return []


def _migrate_journal_entries(conn):
    if not table_exists(conn, 'journal_entries'):
        return 0
    cols = table_columns(conn, 'journal_entries')
    migrated = 0
    # sqlite3.connect 默认 row_factory 是 tuple，这里通过 description 转 dict
    cur = conn.execute('SELECT * FROM journal_entries ORDER BY id ASC')
    names = [d[0] for d in cur.description]
    rows = [dict(zip(names, r)) for r in cur.fetchall()]

    for item in rows:
        marker = f'"migrated_journal_id":{int(item["id"])}'
        exists = conn.execute(
            'SELECT 1 FROM posts WHERE metadata LIKE ? LIMIT 1',
            (f'%{marker}%',),
        ).fetchone()
        if exists:
            continue

        clean_text = (item.get('clean_text') or item.get('raw_text') or '').strip()
        if not clean_text and not item.get('audio_path'):
            continue
        html_content = _build_note_html(clean_text)
        title = auto_title(clean_text, max_length=24, fallback='随记') if clean_text else '语音随记'
        created_at = item.get('recorded_at') or item.get('created_at') or datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
        updated_at = item.get('updated_at') or created_at

        meta = {
            'kind': item.get('kind') or 'moment',
            'mood': item.get('mood') or '',
            'source': item.get('source') or 'journal',
            'raw_text': (item.get('raw_text') or '')[:50000],
            'audio_path': item.get('audio_path') or '',
            'migrated_journal_id': int(item['id']),
        }
        if item.get('energy') is not None:
            meta['energy'] = item['energy']

        access_level = item.get('visibility') if item.get('visibility') in ('private', 'public', 'login') else 'private'
        c = conn.execute('''
            INSERT INTO posts (title, content, is_published, category_id, author_id, access_level,
                               type, post_type, content_format, metadata, created_at, updated_at)
            VALUES (?, ?, 1, NULL, ?, ?, 'note', 'blog', 'html', ?, ?, ?)
        ''', (title, html_content, item['user_id'], access_level,
              json.dumps(meta, ensure_ascii=False, separators=(',', ':')),
              created_at, updated_at))
        post_id = c.lastrowid


        tags = _parse_tags_json(item.get('tags_json')) if 'tags_json' in cols else []
        _set_post_tags_sql(conn, post_id, tags)
        migrated += 1
    return migrated


def _rebuild_posts_fts(conn):
    """通过官方 rebuild 命令从 posts 重建外部内容全文索引，不依赖触发器是否存在、无重复 rowid。"""
    if table_exists(conn, 'posts_fts'):
        try:
            conn.execute("INSERT INTO posts_fts(posts_fts) VALUES('rebuild')")
        except sqlite3.OperationalError as exc:
            logger.warning('posts_fts rebuild 跳过: %s', exc)


def _clean_drafts_snapshots(conn):
    if not table_exists(conn, 'drafts'):
        return 0
    cols = table_columns(conn, 'drafts')
    if 'post_id' not in cols:
        return 0
    cur = conn.execute('SELECT * FROM drafts WHERE post_id IS NULL')
    names = [d[0] for d in cur.description]
    promoted = 0
    for row in (dict(zip(names, r)) for r in cur.fetchall()):
        title = (row.get('title') or '').strip()
        content = row.get('content') or ''
        if not title:
            title = auto_title(content, max_length=24, fallback='未命名草稿')
        content_format = row.get('content_format') if row.get('content_format') in ('html', 'markdown') else 'html'
        access_level = row.get('access_level') if row.get('access_level') in ('public', 'login', 'private') else 'private'
        category_id = row.get('category_id')
        if category_id is not None:
            cat = conn.execute('SELECT id FROM categories WHERE id = ?', (category_id,)).fetchone()
            if not cat:
                category_id = None
        c = conn.execute('''
            INSERT INTO posts (title, content, is_published, category_id, author_id, access_level,
                               type, post_type, content_format, publish_at, created_at, updated_at)
            VALUES (?, ?, 0, ?, ?, ?, 'post', 'blog', ?, NULL, COALESCE(?, CURRENT_TIMESTAMP), COALESCE(?, CURRENT_TIMESTAMP))
        ''', (title, content, category_id, row['user_id'], access_level, content_format,
              row.get('created_at'), row.get('updated_at')))
        new_id = c.lastrowid
        _set_post_tags_sql(conn, new_id, _parse_tags_json(row.get('tags')))
        promoted += 1

    # 删除已转正的 post_id IS NULL 暂存行，以及对应 posts 已不存在、或超 30 天的快照
    conn.execute('DELETE FROM drafts WHERE post_id IS NULL')
    conn.execute('DELETE FROM drafts WHERE post_id NOT IN (SELECT id FROM posts)')
    conn.execute("DELETE FROM drafts WHERE updated_at < datetime('now', '-30 days')")
    return promoted


def _drop_legacy_triggers_and_fts(conn):
    triggers = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name IN ('cards', 'card_annotations', 'journal_entries')"
    ).fetchall()
    for (name,) in triggers:
        conn.execute(f'DROP TRIGGER IF EXISTS "{name}"')

    if table_exists(conn, 'agent_search_fts'):
        row = conn.execute('SELECT COALESCE(MAX(id), 0) FROM posts').fetchone()
        max_post_id = row[0] or 0
        if max_post_id < JOURNAL_ROWID_OFFSET:
            conn.execute(f'DELETE FROM agent_search_fts WHERE rowid >= {JOURNAL_ROWID_OFFSET}')
        else:
            conn.execute('DELETE FROM agent_search_fts WHERE rowid NOT IN (SELECT id FROM posts)')


def _supports_drop_column():
    """ALTER TABLE ... DROP COLUMN 需要 SQLite >= 3.35.0（2021-03）。"""
    return sqlite3.sqlite_version_info >= (3, 35, 0)


def _drop_dead_post_columns(conn):
    """新增 source_url 列；按 SQLite 版本能力决定是否物理删除两个废弃列。

    Debian 11 自带 SQLite 3.34.1、Ubuntu 20.04 自带 3.31.1，均不支持 DROP COLUMN。
    这两个列已无任何代码读写：在 >= 3.35 环境物理删除以保持 schema 干净；在低版本环境
    不通过「重建 posts 主表」强删（重建会牵扯外键引用、FTS 触发器与自增序列，风险高），
    仅删除旧索引并保留无害的历史空列，业务读写完全不受影响。
    """
    conn.execute('DROP INDEX IF EXISTS idx_parent_note')
    if _supports_drop_column():
        cols = table_columns(conn, 'posts')
        for col in ('source_card_ids', 'parent_note_id'):
            if col in cols:
                conn.execute(f'ALTER TABLE posts DROP COLUMN {col}')
                cols.discard(col)
    add_columns_if_missing(conn, 'posts', [('source_url', 'TEXT')])
    conn.execute('CREATE INDEX IF NOT EXISTS idx_posts_source_url ON posts(author_id, source_url)')


def _ensure_extension_category_sql(conn):
    if table_columns(conn, 'categories'):
        # 空字符串 slug 统一归一为 NULL，防止部分唯一索引冲突
        conn.execute("UPDATE categories SET slug = NULL WHERE slug = ''")
        # 同 slug 重复时保留最小 id，其余置 NULL
        duplicates = conn.execute('''
            SELECT slug FROM categories WHERE slug IS NOT NULL GROUP BY slug HAVING COUNT(*) > 1
        ''').fetchall()
        for (slug,) in duplicates:
            first = conn.execute(
                'SELECT id FROM categories WHERE slug = ? ORDER BY id LIMIT 1', (slug,)
            ).fetchone()
            conn.execute('UPDATE categories SET slug = NULL WHERE slug = ? AND id != ?', (slug, first[0]))

    conn.execute('''
        CREATE UNIQUE INDEX IF NOT EXISTS idx_categories_slug_unique
        ON categories(slug) WHERE slug IS NOT NULL
    ''')

    row = conn.execute(
        "SELECT id FROM categories WHERE slug = ? AND space = 'knowledge' ORDER BY id LIMIT 1",
        (EXTENSION_CATEGORY_SLUG,),
    ).fetchone()
    if row:
        cat_id = row[0]
    else:
        row = conn.execute(
            "SELECT id FROM categories WHERE name = ? AND space = 'knowledge' ORDER BY id LIMIT 1",
            (EXTENSION_CATEGORY_NAME,),
        ).fetchone()
        if row:
            cat_id = row[0]
            taken = conn.execute('SELECT id FROM categories WHERE slug = ?', (EXTENSION_CATEGORY_SLUG,)).fetchone()
            if not taken:
                conn.execute('UPDATE categories SET slug = ? WHERE id = ?', (EXTENSION_CATEGORY_SLUG, cat_id))
        else:
            name = EXTENSION_CATEGORY_NAME
            suffix = 2
            while conn.execute('SELECT 1 FROM categories WHERE name = ?', (name,)).fetchone():
                name = f'{EXTENSION_CATEGORY_NAME} {suffix}'
                suffix += 1
            slug = EXTENSION_CATEGORY_SLUG
            slug_suffix = 2
            while conn.execute('SELECT 1 FROM categories WHERE slug = ?', (slug,)).fetchone():
                slug = f'{EXTENSION_CATEGORY_SLUG}-{slug_suffix}'
                slug_suffix += 1
            cur = conn.execute('''
                INSERT INTO categories (name, parent_id, space, slug, description, sort_order)
                VALUES (?, NULL, 'knowledge', ?, ?, -100)
            ''', (name, slug, '浏览器扩展采集的外部网页与选段素材'))
            cat_id = cur.lastrowid

    if table_exists(conn, 'site_settings'):
        # 使用 UPDATE + INSERT 替代 UPSERT（ON CONFLICT DO UPDATE 需 SQLite >= 3.24.0）
        cur = conn.execute(
            'UPDATE site_settings SET value = ? WHERE key = ?',
            (str(cat_id), EXTENSION_CATEGORY_SETTING_KEY),
        )
        if cur.rowcount == 0:
            conn.execute(
                'INSERT INTO site_settings (key, value) VALUES (?, ?)',
                (EXTENSION_CATEGORY_SETTING_KEY, str(cat_id)),
            )
    return cat_id


def _normalize_posts_types_and_categories(conn):
    conn.execute("UPDATE posts SET post_type = 'blog' WHERE post_type IS NULL")
    conn.execute("UPDATE posts SET type = 'post' WHERE post_type = 'knowledge' AND (type IS NULL OR type != 'post')")
    conn.execute("UPDATE posts SET type = 'post' WHERE post_type = 'blog' AND (type IS NULL OR type NOT IN ('post', 'note'))")
    conn.execute("UPDATE posts SET access_level = 'private' WHERE type = 'note' AND (access_level IS NULL OR access_level = '')")

    cat_cols = table_columns(conn, 'categories')
    if 'space' in cat_cols:
        old_cats = conn.execute(
            "SELECT id FROM categories WHERE name = '快速记事' AND COALESCE(space, 'blog') = 'blog'"
        ).fetchall()
    else:
        old_cats = conn.execute("SELECT id FROM categories WHERE name = '快速记事'").fetchall()
    for (cat_id,) in old_cats:
        conn.execute("UPDATE posts SET category_id = NULL WHERE category_id = ? AND type = 'note'", (cat_id,))
        remaining = conn.execute('SELECT COUNT(*) FROM posts WHERE category_id = ?', (cat_id,)).fetchone()[0]
        if remaining == 0:
            conn.execute('DELETE FROM categories WHERE id = ?', (cat_id,))


def _post_checks(conn):
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert 'cards' not in tables, 'cards 表未删除'
    assert 'card_annotations' not in tables, 'card_annotations 表未删除'
    assert 'journal_entries' not in tables, 'journal_entries 表未删除'
    bad = conn.execute('''
        SELECT COUNT(*) FROM posts
        WHERE (post_type = 'knowledge' AND type != 'post')
           OR (post_type = 'blog' AND type NOT IN ('post', 'note'))
    ''').fetchone()[0]
    assert bad == 0, f'仍存在非法 (post_type, type) 组合: {bad} 行'
    fk_errors = conn.execute('PRAGMA foreign_key_check').fetchall()
    assert not fk_errors, f'迁移后出现外键约束错误: {fk_errors[:5]}'


def migrate():
    # 事前冷备（在事务外执行）
    backup_file = _precheck_and_backup()
    if backup_file:
        logger.info('统一内容模型迁移前数据库备份已生成: %s', backup_file)

    with transaction() as conn:
        conn.row_factory = None

        # 确保基础列存在（兼容直接对只跑过部分旧迁移的库执行）
        add_columns_if_missing(conn, 'posts', [
            ('post_type', "TEXT DEFAULT 'blog'"),
            ('type', "TEXT DEFAULT 'post'"),
            ('metadata', 'TEXT'),
            ('publish_at', 'TIMESTAMP'),
            ('deleted_at', 'TIMESTAMP'),
            ('content_format', "TEXT DEFAULT 'html'"),
            ('sort_order', 'INTEGER DEFAULT 0'),
            ('source_post_id', 'INTEGER'),
        ])

        # 1. 早期日常速记迁入 posts(type='note')（表先保留到删表阶段，数据已落地）
        migrated_journal = _migrate_journal_entries(conn)

        # 2. drafts 快照表治理（表保留，post_id IS NULL 转正为正式草稿后清理）
        promoted_drafts = _clean_drafts_snapshots(conn)

        # 3. 清理 FTS 触发器与偏移索引行
        _drop_legacy_triggers_and_fts(conn)

        # 4. 严格按外键顺序删除旧表
        conn.execute('DROP TABLE IF EXISTS card_annotations')
        conn.execute('DROP TABLE IF EXISTS cards')
        conn.execute('DROP TABLE IF EXISTS journal_entries')
        if table_exists(conn, 'journal_fts'):
            conn.execute('DROP TABLE IF EXISTS journal_fts')

        # 5. 清理向量与后台队列残留
        if table_exists(conn, 'embeddings'):
            conn.execute("DELETE FROM embeddings WHERE source_type IN ('card', 'journal')")
        if table_exists(conn, 'background_tasks'):
            conn.execute('''
                DELETE FROM background_tasks
                WHERE status IN ('pending', 'retry')
                  AND kind = 'embedding'
                  AND (payload LIKE '%"card"%' OR payload LIKE '%"journal"%')
            ''')

        # 6. posts 列与索引收敛
        _drop_dead_post_columns(conn)

        # 7. 存量类型规整、默认分类、快速记事分类清理
        _normalize_posts_types_and_categories(conn)
        _ensure_extension_category_sql(conn)

        # 8. 重建全文索引并做提交前一致性自检（含外键检查）
        _rebuild_posts_fts(conn)
        _post_checks(conn)

    print(
        f'✅ 统一内容模型迁移完成（040）：迁移旧日常速记 {migrated_journal} 条，'
        f'转正新建草稿快照 {promoted_drafts} 条，删除卡片/批注/旧速记表'
    )
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '统一内容概念模型（040）迁移'))
