"""文章/知识库文档修订历史与回收站辅助。

修订在更新正文前自动生成快照；回收站使用 posts.deleted_at 软删除。
"""

import json
import logging
import threading
import time

from .db import get_db_context, _safe_replace_post_fts, _safe_delete_post_fts
from backend.utils.model_cache import invalidate_listing

logger = logging.getLogger(__name__)

__all__ = [
    'ensure_revisions_table',
    'create_post_revision',
    'get_post_revisions',
    'get_post_revision',
    'restore_post_revision',
    'soft_delete_post',
    'restore_deleted_post',
    'get_deleted_posts',
    'purge_deleted_post',
    'publish_due_posts',
    'publish_due_posts_throttled',
    'cleanup_post_relations',
]

_due_publish_lock = threading.Lock()
_due_publish_last_run = 0.0


def ensure_revisions_table():
    with get_db_context() as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS post_revisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                post_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                content_format TEXT DEFAULT 'html',
                category_id INTEGER,
                tags_json TEXT,
                access_level TEXT DEFAULT 'public',
                access_password TEXT,
                post_type TEXT DEFAULT 'blog',
                type TEXT DEFAULT 'post',
                author_id INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
            )
        ''')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_revisions_post ON post_revisions(post_id, created_at DESC)')


def _load_tags(conn, post_id):
    rows = conn.execute('SELECT name FROM tags JOIN post_tags ON tags.id = post_tags.tag_id WHERE post_tags.post_id = ?', (post_id,)).fetchall()
    return [row['name'] for row in rows]


def create_post_revision(post_id):
    """保存当前文章快照。返回 revision_id，不存在时返回 None。"""
    ensure_revisions_table()
    with get_db_context() as conn:
        row = conn.execute('SELECT * FROM posts WHERE id = ?', (post_id,)).fetchone()
        if not row:
            return None
        tags = _load_tags(conn, post_id)
        cursor = conn.execute('''
            INSERT INTO post_revisions
                (post_id, title, content, content_format, category_id, tags_json,
                 access_level, access_password, post_type, type, author_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            row['id'], row['title'], row['content'], row['content_format'] or 'html',
            row['category_id'], json.dumps(tags, ensure_ascii=False),
            row['access_level'] or 'public', row['access_password'],
            row['post_type'] or 'blog', row['type'] or 'post', row['author_id'],
        ))
        revision_id = cursor.lastrowid
        # 每个文章保留最近 100 个版本
        conn.execute('''
            DELETE FROM post_revisions WHERE post_id = ? AND id NOT IN (
                SELECT id FROM post_revisions WHERE post_id = ? ORDER BY id DESC LIMIT 100
            )
        ''', (post_id, post_id))
        return revision_id


def get_post_revisions(post_id, limit=50):
    ensure_revisions_table()
    with get_db_context() as conn:
        rows = conn.execute('''
            SELECT * FROM post_revisions WHERE post_id = ?
            ORDER BY created_at DESC, id DESC LIMIT ?
        ''', (post_id, limit)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item['tags'] = json.loads(item.get('tags_json') or '[]')
            except (TypeError, ValueError):
                item['tags'] = []
            result.append(item)
        return result


def get_post_revision(revision_id):
    ensure_revisions_table()
    with get_db_context() as conn:
        row = conn.execute('SELECT * FROM post_revisions WHERE id = ?', (revision_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        try:
            item['tags'] = json.loads(item.get('tags_json') or '[]')
        except (TypeError, ValueError):
            item['tags'] = []
        return item


def restore_post_revision(revision_id):
    """把指定版本写回文章；恢复前会把当前内容再存一份快照。"""
    revision = get_post_revision(revision_id)
    if not revision:
        return False
    post_id = revision['post_id']
    create_post_revision(post_id)
    with get_db_context() as conn:
        conn.execute('''
            UPDATE posts SET title = ?, content = ?, content_format = ?, category_id = ?,
                access_level = ?, access_password = ?, post_type = ?, type = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (
            revision['title'], revision['content'], revision['content_format'],
            revision['category_id'], revision['access_level'], revision['access_password'],
            revision['post_type'], revision['type'], post_id,
        ))
        conn.execute('DELETE FROM post_tags WHERE post_id = ?', (post_id,))
        for name in revision.get('tags') or []:
            cursor = conn.execute('INSERT OR IGNORE INTO tags (name) VALUES (?)', (name,))
            tag_id = cursor.lastrowid
            if not tag_id:
                tag_id = conn.execute('SELECT id FROM tags WHERE name = ?', (name,)).fetchone()['id']
            conn.execute('INSERT OR IGNORE INTO post_tags (post_id, tag_id) VALUES (?, ?)', (post_id, tag_id))
        _safe_replace_post_fts(conn.cursor(), post_id)
    invalidate_listing()
    return True


def cleanup_post_relations(conn, post_id):
    """永久删除文章时清理关联数据。

    SQLite 连接默认不开启外键级联，重建表（migration）时也可能丢掉级联约束，
    因此这里统一手动清理各关联表，避免留下孤儿记录。
    """
    cursor = conn.cursor()
    cursor.execute('DELETE FROM post_tags WHERE post_id = ?', (post_id,))
    cursor.execute('DELETE FROM comments WHERE post_id = ?', (post_id,))
    cursor.execute('DELETE FROM post_revisions WHERE post_id = ?', (post_id,))
    cursor.execute(
        'DELETE FROM note_links WHERE source_post_id = ? OR target_post_id = ?',
        (post_id, post_id),
    )
    cursor.execute('DELETE FROM ai_tag_history WHERE post_id = ?', (post_id,))
    cursor.execute('DELETE FROM drafts WHERE post_id = ?', (post_id,))
    cursor.execute(
        "DELETE FROM embeddings WHERE source_type IN ('post', 'doc') AND source_id = ?",
        (post_id,),
    )
    # 伴侣相关表（schema 中声明了 ON DELETE CASCADE，这里手动兜底）
    for table in (
        'companion_observation_posts',
        'companion_excluded_posts',
        'companion_observations',
        'companion_hypothesis_evidence',
        'companion_conversations',
    ):
        cursor.execute(f'DELETE FROM {table} WHERE post_id = ?', (post_id,))
    try:
        from .embeddings import invalidate_vector_cache
        invalidate_vector_cache()
    except Exception:
        pass


def soft_delete_post(post_id):
    with get_db_context() as conn:
        cursor = conn.execute('UPDATE posts SET deleted_at = CURRENT_TIMESTAMP WHERE id = ? AND deleted_at IS NULL', (post_id,))
        changed = cursor.rowcount > 0
        if changed:
            # 移入回收站后同步删除向量，避免语义搜索浪费候选位（恢复时重新入队重建）
            conn.execute(
                "DELETE FROM embeddings WHERE source_type IN ('post', 'doc') AND source_id = ?",
                (post_id,),
            )
    if changed:
        invalidate_listing()
        try:
            from .embeddings import invalidate_vector_cache
            invalidate_vector_cache()
        except Exception:
            pass
    return changed


def restore_deleted_post(post_id):
    with get_db_context() as conn:
        row = conn.execute('SELECT title, content FROM posts WHERE id = ? AND deleted_at IS NOT NULL', (post_id,)).fetchone()
        if not row:
            return False
        conn.execute('UPDATE posts SET deleted_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?', (post_id,))
    invalidate_listing()
    # 恢复后重建向量（软删除时已清理）
    try:
        from .posts import _enqueue_post_embedding
        _enqueue_post_embedding(post_id)
    except Exception:
        pass
    return True


def get_deleted_posts():
    with get_db_context() as conn:
        rows = conn.execute('''
            SELECT posts.*, users.username AS author_username, users.display_name AS author_display_name
            FROM posts
            LEFT JOIN users ON posts.author_id = users.id
            WHERE posts.deleted_at IS NOT NULL
            ORDER BY posts.deleted_at DESC
        ''').fetchall()
        return [dict(row) for row in rows]


def purge_deleted_post(post_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT id FROM posts WHERE id = ? AND deleted_at IS NOT NULL', (post_id,)
        ).fetchone()
        if not row:
            return False
        cleanup_post_relations(conn, post_id)
        cursor = conn.execute('DELETE FROM posts WHERE id = ?', (post_id,))
        _safe_delete_post_fts(conn.cursor(), post_id)
        deleted = cursor.rowcount > 0
    if deleted:
        invalidate_listing()
    return deleted


def publish_due_posts(limit=100):
    """把到期的定时文章置为已发布，同步 FTS 并触发与手动发布一致的副作用。

    - 保留原定发布时间语义：公开排序与展示使用 ``created_at``，若保留草稿创建时间
      会把刚定时发布的文章排到历史页深处，因此 ``created_at`` 与 ``updated_at``
      统一设为原定 ``publish_at``（而不是延迟触发的当前时刻）。
    - 清空 ``publish_at``（与手动发布约定一致，避免后台误显示「已定时」或下次编辑
      弹出「已忽略定时时间」警告）；后台 ``is_published=1`` 时状态列显示「已发布」。
    - 条件 UPDATE ``AND is_published = 0`` 保证多进程/多入口并发时只有一方真正发布，
      只有实际完成状态翻转的行才会执行副作用，避免重复投递 embedding/伴侣分析。
    """
    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT id, title, content, author_id, publish_at FROM posts
            WHERE is_published = 0 AND publish_at IS NOT NULL
              AND deleted_at IS NULL AND publish_at <= CURRENT_TIMESTAMP
            LIMIT ?
        ''', (limit,))
        rows = cursor.fetchall()
        published = []
        for row in rows:
            cursor.execute(
                '''UPDATE posts SET is_published = 1, publish_at = NULL,
                             created_at = COALESCE(?, created_at),
                             updated_at = COALESCE(?, CURRENT_TIMESTAMP)
                WHERE id = ? AND is_published = 0 AND deleted_at IS NULL''',
                (row['publish_at'], row['publish_at'], row['id']),
            )
            if cursor.rowcount != 1:
                continue
            _safe_replace_post_fts(cursor, row['id'])
            published.append((row['id'], row['author_id']))
        conn.commit()

    if published:
        invalidate_listing()
    from .posts import _enqueue_companion_analysis, _enqueue_post_embedding
    for post_id, author_id in published:
        # 提交后 best-effort 触发向量与伴侣分析，单个失败不影响其余文章
        try:
            _enqueue_post_embedding(post_id)
        except Exception:
            pass
        try:
            _enqueue_companion_analysis(post_id, author_id)
        except Exception:
            pass
    return len(published)


def publish_due_posts_throttled(min_interval=15):
    """页面请求里的定时发布兜底：短窗口内合并检查，避免每次 GET 都跑一轮。"""
    global _due_publish_last_run
    now = time.monotonic()
    with _due_publish_lock:
        if now - _due_publish_last_run < min_interval:
            return 0
        _due_publish_last_run = now
    from backend.models import publish_due_posts
    return publish_due_posts()
