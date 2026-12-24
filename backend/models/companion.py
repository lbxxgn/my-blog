"""个人成长伴侣的设置、长期记忆、证据、单篇与连续对话、月度回顾。"""

import json
import sqlite3

from .db import get_db_context

__all__ = [
    'get_companion_settings',
    'update_companion_settings',
    'save_memory_candidate',
    'list_companion_memories',
    'get_memory_context',
    'update_companion_memory',
    'delete_companion_memory',
    'list_companion_memory_events',
    'get_companion_analysis_hash',
    'mark_companion_post_analyzed',
    'get_or_create_conversation',
    'get_or_create_general_conversation',
    'get_general_conversation',
    'get_conversation_for_post',
    'get_companion_conversation',
    'add_companion_message',
    'list_companion_messages',
    'request_companion_review',
    'get_companion_review',
    'list_companion_reviews',
    'complete_companion_review',
    'fail_companion_review',
]

MEMORY_KINDS = {'experience', 'preference', 'theme', 'pattern', 'change'}
MEMORY_STATUSES = {'candidate', 'confirmed', 'rejected', 'outdated'}


def get_companion_settings(user_id):
    defaults = {
        'enabled': False,
        'include_private': False,
        'include_unpublished': False,
    }
    try:
        with get_db_context() as conn:
            row = conn.execute(
                'SELECT * FROM companion_settings WHERE user_id = ?',
                (user_id,),
            ).fetchone()
    except sqlite3.OperationalError:
        return defaults
    if not row:
        return defaults
    return {key: bool(row[key]) for key in defaults}


def update_companion_settings(user_id, enabled=False, include_private=False,
                              include_unpublished=False):
    with get_db_context() as conn:
        conn.execute(
            '''
            INSERT INTO companion_settings (
                user_id, enabled, include_private, include_unpublished
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                enabled = excluded.enabled,
                include_private = excluded.include_private,
                include_unpublished = excluded.include_unpublished,
                updated_at = CURRENT_TIMESTAMP
            ''',
            (user_id, int(enabled), int(include_private), int(include_unpublished)),
        )
    return get_companion_settings(user_id)


def save_memory_candidate(user_id, kind, content, post_id, quote):
    if kind not in MEMORY_KINDS:
        raise ValueError('无效的记忆类型')
    content = ' '.join((content or '').split()).strip()
    quote = ' '.join((quote or '').split()).strip()
    if not content or not quote:
        raise ValueError('记忆内容和原文证据不能为空')

    with get_db_context() as conn:
        existing = conn.execute(
            '''
            SELECT id, status FROM companion_memories
            WHERE user_id = ? AND kind = ? AND content = ?
            ORDER BY id LIMIT 1
            ''',
            (user_id, kind, content),
        ).fetchone()
        if existing:
            memory_id = existing['id']
            if existing['status'] == 'outdated':
                conn.execute(
                    "UPDATE companion_memories SET status = 'candidate' WHERE id = ?",
                    (memory_id,),
                )
                conn.execute(
                    '''
                    INSERT INTO companion_memory_events (memory_id, user_id, event_type, content)
                    VALUES (?, ?, 'reactivated', ?)
                    ''',
                    (memory_id, user_id, content),
                )
        else:
            cursor = conn.execute(
                '''
                INSERT INTO companion_memories (user_id, kind, content)
                VALUES (?, ?, ?)
                ''',
                (user_id, kind, content),
            )
            memory_id = cursor.lastrowid
            conn.execute(
                '''
                INSERT INTO companion_memory_events (memory_id, user_id, event_type, content)
                VALUES (?, ?, 'created', ?)
                ''',
                (memory_id, user_id, content),
            )
        conn.execute(
            '''
            INSERT OR IGNORE INTO companion_memory_evidence (memory_id, post_id, quote)
            VALUES (?, ?, ?)
            ''',
            (memory_id, post_id, quote),
        )
        conn.execute(
            'UPDATE companion_memories SET updated_at = CURRENT_TIMESTAMP WHERE id = ?',
            (memory_id,),
        )
    return memory_id


def list_companion_memories(user_id, limit=100):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT * FROM companion_memories
            WHERE user_id = ? AND status != 'rejected'
            ORDER BY CASE status
                WHEN 'confirmed' THEN 0
                WHEN 'candidate' THEN 1
                ELSE 2
            END, updated_at DESC, id DESC
            LIMIT ?
            ''',
            (user_id, limit),
        ).fetchall()
        memories = [dict(row) for row in rows]
        if not memories:
            return []
        evidence_rows = conn.execute(
            '''
            SELECT e.id, e.memory_id, e.post_id, e.quote, e.created_at,
                   p.title AS post_title, p.created_at AS post_created_at
            FROM companion_memory_evidence e
            JOIN companion_memories m ON m.id = e.memory_id
            LEFT JOIN posts p ON p.id = e.post_id
            WHERE m.user_id = ?
            ORDER BY e.id DESC
            ''',
            (user_id,),
        ).fetchall()

    by_memory = {memory['id']: [] for memory in memories}
    for row in evidence_rows:
        item = dict(row)
        item['url'] = f"/post/{item['post_id']}"
        by_memory[item['memory_id']].append(item)
    for memory in memories:
        memory['evidence'] = by_memory[memory['id']]
    return memories


def list_companion_memory_events(user_id, limit=40):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT e.id, e.memory_id, e.event_type, e.content, e.created_at,
                   m.kind, m.status
            FROM companion_memory_events e
            LEFT JOIN companion_memories m ON m.id = e.memory_id
            WHERE e.user_id = ?
            ORDER BY e.created_at DESC, e.id DESC
            LIMIT ?
            ''',
            (user_id, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def get_memory_context(user_id, limit=30, settings=None):
    conditions = [
        'm.user_id = ?',
        "m.status IN ('candidate', 'confirmed')",
    ]
    params = [user_id]
    if settings is not None:
        evidence_conditions = [
            'e.memory_id = m.id',
            'p.author_id = m.user_id',
            "p.post_type = 'blog'",
            "p.type IN ('post', 'note')",
            'p.deleted_at IS NULL',
        ]
        if not settings.get('include_unpublished'):
            evidence_conditions.append('p.is_published = 1')
        if not settings.get('include_private'):
            evidence_conditions.append("p.access_level = 'public'")
        conditions.append(
            'EXISTS (SELECT 1 FROM companion_memory_evidence e '
            'JOIN posts p ON p.id = e.post_id WHERE '
            + ' AND '.join(evidence_conditions) + ')'
        )
    params.append(limit)
    with get_db_context() as conn:
        rows = conn.execute(
            f'''
            SELECT m.id, m.kind, m.content, m.status FROM companion_memories m
            WHERE {' AND '.join(conditions)}
            ORDER BY CASE m.status WHEN 'confirmed' THEN 0 ELSE 1 END,
                     m.updated_at DESC, m.id DESC
            LIMIT ?
            ''',
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def update_companion_memory(user_id, memory_id, status=None, content=None):
    if status is not None and status not in MEMORY_STATUSES:
        raise ValueError('无效的记忆状态')
    updates = []
    params = []
    if status is not None:
        updates.append('status = ?')
        params.append(status)
    if content is not None:
        content = ' '.join(content.split()).strip()
        if not content or len(content) > 500:
            raise ValueError('记忆内容应为 1～500 字')
        updates.append('content = ?')
        params.append(content)
    if not updates:
        return False
    updates.append('updated_at = CURRENT_TIMESTAMP')
    params.extend((memory_id, user_id))
    with get_db_context() as conn:
        cursor = conn.execute(
            f"UPDATE companion_memories SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
            params,
        )
        if cursor.rowcount:
            saved = conn.execute(
                'SELECT content FROM companion_memories WHERE id = ?',
                (memory_id,),
            ).fetchone()
            event_type = status or 'edited'
            conn.execute(
                '''
                INSERT INTO companion_memory_events (memory_id, user_id, event_type, content)
                VALUES (?, ?, ?, ?)
                ''',
                (memory_id, user_id, event_type, saved['content']),
            )
    return cursor.rowcount > 0


def delete_companion_memory(user_id, memory_id):
    with get_db_context() as conn:
        owned = conn.execute(
            'SELECT id FROM companion_memories WHERE id = ? AND user_id = ?',
            (memory_id, user_id),
        ).fetchone()
        if not owned:
            return False
        conn.execute('DELETE FROM companion_memory_evidence WHERE memory_id = ?', (memory_id,))
        conn.execute('DELETE FROM companion_memory_events WHERE memory_id = ?', (memory_id,))
        cursor = conn.execute('DELETE FROM companion_memories WHERE id = ?', (memory_id,))
    return cursor.rowcount > 0


def get_companion_analysis_hash(user_id, post_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT content_hash FROM companion_post_analysis WHERE user_id = ? AND post_id = ?',
            (user_id, post_id),
        ).fetchone()
    return row['content_hash'] if row else None


def mark_companion_post_analyzed(user_id, post_id, content_hash):
    with get_db_context() as conn:
        conn.execute(
            '''
            INSERT INTO companion_post_analysis (user_id, post_id, content_hash)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id, post_id) DO UPDATE SET
                content_hash = excluded.content_hash,
                analyzed_at = CURRENT_TIMESTAMP
            ''',
            (user_id, post_id, content_hash),
        )


def get_or_create_conversation(user_id, post_id, title):
    with get_db_context() as conn:
        conn.execute(
            '''
            INSERT INTO companion_conversations (user_id, post_id, title)
            VALUES (?, ?, ?)
            ON CONFLICT DO NOTHING
            ''',
            (user_id, post_id, title),
        )
        row = conn.execute(
            'SELECT * FROM companion_conversations WHERE user_id = ? AND post_id = ?',
            (user_id, post_id),
        ).fetchone()
    return dict(row)


def get_or_create_general_conversation(user_id):
    with get_db_context() as conn:
        conn.execute(
            '''
            INSERT INTO companion_conversations (user_id, post_id, title)
            VALUES (?, NULL, '和自己聊聊')
            ON CONFLICT DO NOTHING
            ''',
            (user_id,),
        )
        row = conn.execute(
            '''
            SELECT * FROM companion_conversations
            WHERE user_id = ? AND post_id IS NULL
            ORDER BY id LIMIT 1
            ''',
            (user_id,),
        ).fetchone()
    return dict(row)


def get_general_conversation(user_id):
    with get_db_context() as conn:
        row = conn.execute(
            '''
            SELECT * FROM companion_conversations
            WHERE user_id = ? AND post_id IS NULL
            ORDER BY id LIMIT 1
            ''',
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def get_conversation_for_post(user_id, post_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_conversations WHERE user_id = ? AND post_id = ?',
            (user_id, post_id),
        ).fetchone()
    return dict(row) if row else None


def get_companion_conversation(user_id, conversation_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_conversations WHERE id = ? AND user_id = ?',
            (conversation_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def _message_dict(row):
    message = dict(row)
    try:
        message['sources'] = json.loads(message.pop('sources_json') or '[]')
    except (KeyError, json.JSONDecodeError):
        message['sources'] = []
        message.pop('sources_json', None)
    return message


def add_companion_message(conversation_id, role, content, sources=None):
    if role not in {'user', 'assistant'}:
        raise ValueError('无效的消息角色')
    content = (content or '').strip()
    if not content:
        raise ValueError('消息不能为空')
    sources_json = json.dumps(sources or [], ensure_ascii=False)
    with get_db_context() as conn:
        cursor = conn.execute(
            '''
            INSERT INTO companion_messages (conversation_id, role, content, sources_json)
            VALUES (?, ?, ?, ?)
            ''',
            (conversation_id, role, content, sources_json),
        )
        conn.execute(
            'UPDATE companion_conversations SET updated_at = CURRENT_TIMESTAMP WHERE id = ?',
            (conversation_id,),
        )
        row = conn.execute(
            'SELECT * FROM companion_messages WHERE id = ?',
            (cursor.lastrowid,),
        ).fetchone()
    return _message_dict(row)


def list_companion_messages(conversation_id, limit=100):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT * FROM (
                SELECT * FROM companion_messages
                WHERE conversation_id = ?
                ORDER BY id DESC LIMIT ?
            ) ORDER BY id
            ''',
            (conversation_id, limit),
        ).fetchall()
    return [_message_dict(row) for row in rows]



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
