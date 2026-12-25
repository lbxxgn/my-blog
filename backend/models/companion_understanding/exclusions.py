"""深度理解引擎的数据访问：只写新证据层，不覆盖原始文章和旧记忆。 - exclusions"""

import sqlite3
from ..db import get_db_context
from ..companion import _mark_profile_stale


def set_companion_post_excluded(user_id, post_id, excluded=True):
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT id FROM posts WHERE id = ? AND author_id = ? AND post_type = 'blog' AND type IN ('post', 'note')",
            (post_id, user_id),
        ).fetchone()
        if not row:
            return False
        if excluded:
            conn.execute(
                'INSERT OR IGNORE INTO companion_excluded_posts (user_id, post_id) VALUES (?, ?)',
                (user_id, post_id),
            )
        else:
            conn.execute(
                'DELETE FROM companion_excluded_posts WHERE user_id = ? AND post_id = ?',
                (user_id, post_id),
            )
        _mark_profile_stale(conn, user_id)
    return True


def is_companion_post_excluded(user_id, post_id):
    try:
        with get_db_context() as conn:
            row = conn.execute(
                'SELECT 1 FROM companion_excluded_posts WHERE user_id = ? AND post_id = ?',
                (user_id, post_id),
            ).fetchone()
    except sqlite3.OperationalError:
        return False
    return bool(row)


def list_companion_excluded_posts(user_id, limit=100):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT p.id, p.title, p.created_at, e.created_at AS excluded_at
            FROM companion_excluded_posts e
            JOIN posts p ON p.id = e.post_id
            WHERE e.user_id = ?
            ORDER BY e.created_at DESC, p.id DESC LIMIT ?
            ''',
            (user_id, min(max(int(limit), 1), 500)),
        ).fetchall()
    result = [dict(row) for row in rows]
    for item in result:
        item['url'] = f"/post/{item['id']}"
    return result


def force_reinclude_companion_post(user_id, post_id):
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT id FROM posts WHERE id = ? AND author_id = ? AND post_type = 'blog'",
            (post_id, user_id),
        ).fetchone()
        if not row:
            return False
        conn.execute(
            '''
            INSERT INTO companion_observation_posts (user_id, post_id, status, force_include, content_hash)
            VALUES (?, ?, 'pending', 1, '')
            ON CONFLICT(user_id, post_id) DO UPDATE SET
                status = 'pending', force_include = 1, content_hash = '', error = NULL
            ''',
            (user_id, post_id),
        )
    return True
