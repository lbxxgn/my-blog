"""深度理解引擎的数据访问：只写新证据层，不覆盖原始文章和旧记忆。 - runs"""

import sqlite3
from ..db import get_db_context
from ..companion import build_companion_scope


def create_companion_understanding_run(user_id, days, total_posts):
    try:
        with get_db_context() as conn:
            cursor = conn.execute(
                '''
                INSERT INTO companion_understanding_runs (user_id, days, status, total_posts)
                VALUES (?, ?, 'pending', ?)
                ''',
                (user_id, int(days), int(total_posts)),
            )
            row = conn.execute(
                'SELECT * FROM companion_understanding_runs WHERE id = ?',
                (cursor.lastrowid,),
            ).fetchone()
        return dict(row)
    except sqlite3.IntegrityError:
        return None


def get_active_companion_understanding_run(user_id):
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT * FROM companion_understanding_runs WHERE user_id = ? AND status IN ('pending', 'running') ORDER BY id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def get_companion_understanding_run(user_id, run_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_understanding_runs WHERE id = ? AND user_id = ?',
            (run_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def get_latest_companion_understanding_run(user_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_understanding_runs WHERE user_id = ? ORDER BY id DESC LIMIT 1',
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def update_companion_understanding_run(run_id, data):
    allowed = {'status', 'total_posts', 'error', 'days', 'cursor_id'}
    updates, params = [], []
    for key, value in data.items():
        if key in allowed:
            updates.append(f'{key} = ?')
            params.append(value)
    if not updates:
        return False
    updates.append('updated_at = CURRENT_TIMESTAMP')
    params.append(run_id)
    with get_db_context() as conn:
        cursor = conn.execute(
            f"UPDATE companion_understanding_runs SET {', '.join(updates)} WHERE id = ?",
            params,
        )
    return cursor.rowcount > 0


def add_companion_run_progress(run_id, processed=0, noise=0, failed=0, observations=0):
    with get_db_context() as conn:
        conn.execute(
            '''
            UPDATE companion_understanding_runs
            SET processed_posts = processed_posts + ?,
                noise_posts = noise_posts + ?,
                failed_posts = failed_posts + ?,
                observation_count = observation_count + ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            ''',
            (processed, noise, failed, observations, run_id),
        )


def get_companion_understanding_counts(user_id, settings):
    conditions, params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
    where_scope = ' AND '.join(conditions)
    with get_db_context() as conn:
        observations = conn.execute(
            f'SELECT COUNT(*) FROM companion_observations o JOIN posts p ON p.id = o.post_id WHERE o.user_id = ? AND {where_scope}',
            [user_id, *params],
        ).fetchone()[0]
        meta_rows = conn.execute(
            'SELECT status, COUNT(*) AS cnt FROM companion_observation_posts WHERE user_id = ? GROUP BY status',
            (user_id,),
        ).fetchall()
        hyp_rows = conn.execute(
            'SELECT status, COUNT(*) AS cnt FROM companion_hypotheses WHERE user_id = ? GROUP BY status',
            (user_id,),
        ).fetchall()
        assertions = conn.execute(
            "SELECT COUNT(*) FROM companion_user_assertions WHERE user_id = ? AND status = 'active'",
            (user_id,),
        ).fetchone()[0]
    return {
        'observations': observations,
        'observation_posts': {row['status']: row['cnt'] for row in meta_rows},
        'hypotheses': {row['status']: row['cnt'] for row in hyp_rows},
        'assertions': assertions,
    }


def update_companion_conversation_summary(conversation_id, user_id, summary, until_id):
    with get_db_context() as conn:
        cursor = conn.execute(
            '''
            UPDATE companion_conversations
            SET summary_text = ?, summary_until_id = ?
            WHERE id = ? AND user_id = ?
            ''',
            (summary[:6000], int(until_id), conversation_id, user_id),
        )
    return cursor.rowcount > 0


def count_companion_messages(conversation_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT COUNT(*) AS cnt, MAX(id) AS max_id FROM companion_messages WHERE conversation_id = ?',
            (conversation_id,),
        ).fetchone()
    return row['cnt'], row['max_id'] or 0
