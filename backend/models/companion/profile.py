"""个人伴侣：设置、长期线索、完整画像、连续对话、决策卡片与月度回顾。 - profile"""

import json
import sqlite3
from ..db import get_db_context


def _mark_profile_stale(conn, user_id):
    try:
        conn.execute(
            'UPDATE companion_profile SET is_stale = 1 WHERE user_id = ?',
            (user_id,),
        )
        conn.execute(
            '''
            INSERT OR IGNORE INTO companion_profile (user_id, status, is_stale)
            VALUES (?, 'empty', 1)
            ''',
            (user_id,),
        )
    except sqlite3.OperationalError:
        pass


def _profile_dict(row, user_id=None):
    if not row:
        return {
            'user_id': user_id,
            'status': 'empty',
            'content': '',
            'sources': [],
            'source_count': 0,
            'decision_count': 0,
            'memory_count': 0,
            'profile_card_count': 0,
            'is_stale': True,
            'paragraphs': [],
            'change_summary': [],
            'error': None,
            'updated_at': None,
        }
    profile = dict(row)
    for field, target in (
        ('sources_json', 'sources'),
        ('paragraphs_json', 'paragraphs'),
        ('change_summary_json', 'change_summary'),
    ):
        try:
            profile[target] = json.loads(profile.pop(field) or '[]')
        except (KeyError, json.JSONDecodeError):
            profile[target] = []
            profile.pop(field, None)
    profile['is_stale'] = bool(profile.get('is_stale'))
    return profile


def get_companion_profile(user_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_profile WHERE user_id = ?',
            (user_id,),
        ).fetchone()
    return _profile_dict(row, user_id)


def request_companion_profile(user_id):
    with get_db_context() as conn:
        cursor = conn.execute(
            '''
            INSERT INTO companion_profile (user_id, status, is_stale)
            VALUES (?, 'pending', 1)
            ON CONFLICT(user_id) DO NOTHING
            ''',
            (user_id,),
        )
        row = conn.execute(
            'SELECT * FROM companion_profile WHERE user_id = ?',
            (user_id,),
        ).fetchone()
        if cursor.rowcount:
            return _profile_dict(row), True
        if row['status'] in ('pending', 'running'):
            return _profile_dict(row), False
        conn.execute(
            '''
            UPDATE companion_profile
            SET status = 'pending', error = NULL, is_stale = 1
            WHERE user_id = ?
            ''',
            (user_id,),
        )
        row = conn.execute(
            'SELECT * FROM companion_profile WHERE user_id = ?',
            (user_id,),
        ).fetchone()
    return _profile_dict(row), True


def mark_companion_profile_running(user_id):
    with get_db_context() as conn:
        conn.execute(
            "UPDATE companion_profile SET status = 'running' WHERE user_id = ? AND status IN ('pending', 'failed')",
            (user_id,),
        )


def complete_companion_profile(user_id, content, sources, source_count, decision_count,
                               source_signature, model=None, tokens_used=0, is_stale=False,
                               paragraphs=None, change_summary=None, trigger_summary='',
                               memory_count=0, profile_card_count=0):
    paragraphs = paragraphs or []
    change_summary = change_summary or []
    with get_db_context() as conn:
        conn.execute(
            '''
            INSERT INTO companion_profile (
                user_id, status, content, sources_json, source_count, decision_count,
                memory_count, profile_card_count,
                source_signature, is_stale, model, tokens_used,
                paragraphs_json, change_summary_json
            ) VALUES (?, 'ready', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                status = 'ready',
                content = excluded.content,
                sources_json = excluded.sources_json,
                source_count = excluded.source_count,
                decision_count = excluded.decision_count,
                memory_count = excluded.memory_count,
                profile_card_count = excluded.profile_card_count,
                source_signature = excluded.source_signature,
                is_stale = excluded.is_stale,
                model = excluded.model,
                tokens_used = excluded.tokens_used,
                paragraphs_json = excluded.paragraphs_json,
                change_summary_json = excluded.change_summary_json,
                error = NULL,
                updated_at = CURRENT_TIMESTAMP
            ''',
            (
                user_id,
                content,
                json.dumps(sources, ensure_ascii=False),
                source_count,
                decision_count,
                memory_count,
                profile_card_count,
                source_signature,
                int(is_stale),
                model,
                tokens_used,
                json.dumps(paragraphs, ensure_ascii=False),
                json.dumps(change_summary, ensure_ascii=False),
            ),
        )
        conn.execute(
            '''
            INSERT INTO companion_profile_versions (
                user_id, content, paragraphs_json, change_summary_json,
                sources_json, source_signature, trigger_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                user_id, content, json.dumps(paragraphs, ensure_ascii=False),
                json.dumps(change_summary, ensure_ascii=False),
                json.dumps(sources, ensure_ascii=False), source_signature, trigger_summary[:500],
            ),
        )
        conn.execute(
            '''
            DELETE FROM companion_profile_versions
            WHERE user_id = ? AND id NOT IN (
                SELECT id FROM companion_profile_versions
                WHERE user_id = ? ORDER BY id DESC LIMIT 20
            )
            ''',
            (user_id, user_id),
        )
    return get_companion_profile(user_id)


def list_companion_profile_versions(user_id, limit=10):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT id, user_id, content, source_signature, trigger_summary, created_at
            FROM companion_profile_versions
            WHERE user_id = ? ORDER BY id DESC LIMIT ?
            ''',
            (user_id, min(max(int(limit), 1), 20)),
        ).fetchall()
    return [dict(row) for row in rows]


def fail_companion_profile(user_id, error):
    with get_db_context() as conn:
        conn.execute(
            '''
            UPDATE companion_profile
            SET status = 'failed', error = ?, is_stale = 1
            WHERE user_id = ? AND status IN ('pending', 'running', 'failed')
            ''',
            (str(error)[:500], user_id),
        )
