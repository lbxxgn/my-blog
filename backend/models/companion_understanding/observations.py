"""深度理解引擎的数据访问：只写新证据层，不覆盖原始文章和旧记忆。 - observations"""

from ..db import get_db_context
from ..companion import build_companion_scope, _mark_profile_stale

from .common import (
    OBSERVATION_KINDS,
    SOURCE_CLASSES,
    _clean,
)


def get_companion_observation_meta(user_id, post_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_observation_posts WHERE user_id = ? AND post_id = ?',
            (user_id, post_id),
        ).fetchone()
    return dict(row) if row else None


def get_companion_observation_meta_map(user_id):
    with get_db_context() as conn:
        rows = conn.execute(
            'SELECT * FROM companion_observation_posts WHERE user_id = ?', (user_id,),
        ).fetchall()
    return {row['post_id']: dict(row) for row in rows}


def save_companion_observations(user_id, post_id, content_hash, author_text, source_class,
                                noise_reason, importance, observations, observed_at):
    if source_class not in SOURCE_CLASSES:
        source_class = 'mixed'
    with get_db_context() as conn:
        owned = conn.execute(
            'SELECT id FROM posts WHERE id = ? AND author_id = ?',
            (post_id, user_id),
        ).fetchone()
        if not owned:
            raise ValueError('记录不存在或不属于当前用户')
        previous = conn.execute(
            'SELECT COUNT(*) AS cnt FROM companion_observations WHERE user_id = ? AND post_id = ?',
            (user_id, post_id),
        ).fetchone()['cnt']
        conn.execute(
            'DELETE FROM companion_observations WHERE user_id = ? AND post_id = ?',
            (user_id, post_id),
        )
        inserted = 0
        for item in observations:
            kind = item.get('kind')
            summary = _clean(item.get('summary'), 500)
            quote = _clean(item.get('quote'), 500)
            situation = _clean(item.get('situation'), 300)
            if kind not in OBSERVATION_KINDS or not summary or not quote:
                continue
            if quote not in author_text:
                continue
            weight = item.get('weight', importance or 0.8)
            try:
                weight = min(max(float(weight), 0.05), 1.5)
            except (TypeError, ValueError):
                weight = 0.8
            cursor = conn.execute(
                '''
                INSERT OR IGNORE INTO companion_observations (
                    user_id, post_id, kind, summary, quote, situation,
                    source_class, weight, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                (user_id, post_id, kind, summary, quote, situation, source_class, weight, observed_at),
            )
            inserted += cursor.rowcount
        status = 'noise' if source_class in ('technical', 'quote_repost', 'noise') and not inserted else 'done'
        conn.execute(
            '''
            INSERT INTO companion_observation_posts (
                user_id, post_id, content_hash, status, source_class,
                noise_reason, importance, force_include, error, analyzed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, COALESCE((SELECT force_include FROM companion_observation_posts WHERE user_id = ? AND post_id = ?), 0), NULL, CURRENT_TIMESTAMP)
            ON CONFLICT(user_id, post_id) DO UPDATE SET
                content_hash = excluded.content_hash,
                status = excluded.status,
                source_class = excluded.source_class,
                noise_reason = excluded.noise_reason,
                importance = excluded.importance,
                error = NULL,
                analyzed_at = CURRENT_TIMESTAMP
            ''',
            (
                user_id, post_id, content_hash, status, source_class,
                _clean(noise_reason, 300), float(importance or 0), user_id, post_id,
            ),
        )
        if inserted or previous:
            _mark_profile_stale(conn, user_id)
    return inserted, status


def mark_companion_observation_failed(user_id, post_id, content_hash, error):
    with get_db_context() as conn:
        conn.execute(
            '''
            INSERT INTO companion_observation_posts (
                user_id, post_id, content_hash, status, error, analyzed_at
            ) VALUES (?, ?, ?, 'failed', ?, CURRENT_TIMESTAMP)
            ON CONFLICT(user_id, post_id) DO UPDATE SET
                content_hash = excluded.content_hash,
                status = 'failed',
                error = excluded.error,
                analyzed_at = CURRENT_TIMESTAMP
            ''',
            (user_id, post_id, content_hash, str(error)[:500]),
        )


def list_companion_observations(user_id, settings=None, limit=2000, post_ids=None):
    params = [user_id]
    if settings is not None:
        conditions, scope_params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
        where = ['o.user_id = ?'] + conditions
        params.extend(scope_params)
        sql_from = 'FROM companion_observations o JOIN posts p ON p.id = o.post_id'
    else:
        where = ['o.user_id = ?']
        sql_from = 'FROM companion_observations o'
    if post_ids is not None:
        ids = [int(value) for value in post_ids if isinstance(value, int) and value > 0][:1000]
        if not ids:
            return []
        placeholders = ', '.join('?' for _ in ids)
        column = 'o.post_id'
        where.append(f'{column} IN ({placeholders})')
        params.extend(ids)
    params.append(min(max(int(limit), 1), 10000))
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT o.* {sql_from} WHERE {' AND '.join(where)} ORDER BY o.observed_at DESC, o.id DESC LIMIT ?",
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def list_noise_companion_posts(user_id, limit=50):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT m.post_id AS id, p.title, m.noise_reason, m.source_class, m.analyzed_at, m.force_include
            FROM companion_observation_posts m
            JOIN posts p ON p.id = m.post_id
            WHERE m.user_id = ? AND m.status = 'noise'
            ORDER BY m.analyzed_at DESC LIMIT ?
            ''',
            (user_id, min(max(int(limit), 1), 200)),
        ).fetchall()
    result = [dict(row) for row in rows]
    for item in result:
        item['url'] = f"/post/{item['id']}"
    return result
