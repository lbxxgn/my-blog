"""个人伴侣：设置、长期线索、完整画像、连续对话、决策卡片与月度回顾。 - reviews"""

import json
from ..db import get_db_context


def _review_dict(row):
    review = dict(row)
    try:
        review['sources'] = json.loads(review.pop('sources_json') or '[]')
    except (KeyError, json.JSONDecodeError):
        review['sources'] = []
        review.pop('sources_json', None)
    return review


def request_companion_review(user_id, period):
    with get_db_context() as conn:
        cursor = conn.execute(
            '''
            INSERT INTO companion_reviews (user_id, period)
            VALUES (?, ?)
            ON CONFLICT(user_id, period) DO NOTHING
            ''',
            (user_id, period),
        )
        row = conn.execute(
            'SELECT * FROM companion_reviews WHERE user_id = ? AND period = ?',
            (user_id, period),
        ).fetchone()
        if cursor.rowcount:
            return _review_dict(row), True
        if row['status'] in ('pending', 'running'):
            return _review_dict(row), False
        conn.execute(
            '''
            UPDATE companion_reviews
            SET status = 'pending', content = '', sources_json = '[]',
                source_count = 0, model = NULL, tokens_used = 0,
                error = NULL, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            ''',
            (row['id'],),
        )
        row = conn.execute(
            'SELECT * FROM companion_reviews WHERE id = ?',
            (row['id'],),
        ).fetchone()
    return _review_dict(row), True


def get_companion_review(user_id, period):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_reviews WHERE user_id = ? AND period = ?',
            (user_id, period),
        ).fetchone()
    return _review_dict(row) if row else None


def list_companion_reviews(user_id, limit=12):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT * FROM companion_reviews
            WHERE user_id = ?
            ORDER BY period DESC LIMIT ?
            ''',
            (user_id, limit),
        ).fetchall()
    return [_review_dict(row) for row in rows]


def complete_companion_review(user_id, period, content, sources, source_count,
                              model=None, tokens_used=0):
    with get_db_context() as conn:
        conn.execute(
            '''
            UPDATE companion_reviews
            SET status = 'done', content = ?, sources_json = ?, source_count = ?,
                model = ?, tokens_used = ?, error = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE user_id = ? AND period = ?
            ''',
            (
                content,
                json.dumps(sources, ensure_ascii=False),
                source_count,
                model,
                tokens_used,
                user_id,
                period,
            ),
        )
    return get_companion_review(user_id, period)


def fail_companion_review(user_id, period, error):
    with get_db_context() as conn:
        conn.execute(
            '''
            UPDATE companion_reviews
            SET status = 'failed', error = ?, updated_at = CURRENT_TIMESTAMP
            WHERE user_id = ? AND period = ?
            ''',
            (str(error)[:500], user_id, period),
        )
