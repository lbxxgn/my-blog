"""个人伴侣：设置、长期线索、完整画像、连续对话、决策卡片与月度回顾。 - memories"""

import sqlite3
from ..db import get_db_context

from .profile import (
    _mark_profile_stale,
)
from .settings import (
    build_companion_scope,
)


MEMORY_KINDS = {'experience', 'preference', 'theme', 'pattern', 'change'}


MEMORY_STATUSES = {'candidate', 'confirmed', 'rejected', 'outdated'}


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
        _mark_profile_stale(conn, user_id)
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


def _evidence_scope_conditions(user_id, settings, longterm=True):
    scope_conditions, scope_params = build_companion_scope(
        user_id, settings, longterm=longterm, prefix='p.')
    conditions = ['e.memory_id = m.id', 'p.author_id = m.user_id'] + scope_conditions
    return conditions, scope_params


def get_memory_context(user_id, limit=30, settings=None):
    conditions = ['m.user_id = ?', "m.status = 'confirmed'"]
    params = [user_id]
    if settings is not None:
        evidence_conditions, evidence_params = _evidence_scope_conditions(user_id, settings)
        conditions.append(
            'EXISTS (SELECT 1 FROM companion_memory_evidence e '
            'JOIN posts p ON p.id = e.post_id WHERE '
            + ' AND '.join(evidence_conditions) + ')'
        )
        params.extend(evidence_params)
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


def get_profile_memory_material(user_id, settings, limit=60):
    evidence_conditions, scope_params = _evidence_scope_conditions(user_id, settings)
    scope_sql = ' AND '.join(evidence_conditions)
    with get_db_context() as conn:
        rows = conn.execute(
            f'''
            SELECT m.id, m.kind, m.content, m.status, m.updated_at
            FROM companion_memories m
            WHERE m.user_id = ? AND m.status = 'confirmed'
              AND EXISTS (
                  SELECT 1 FROM companion_memory_evidence e
                  JOIN posts p ON p.id = e.post_id
                  WHERE {scope_sql}
              )
            ORDER BY m.updated_at DESC, m.id DESC
            LIMIT ?
            ''',
            (user_id, *scope_params, limit),
        ).fetchall()
        memories = [dict(row) for row in rows]
        if not memories:
            return []
        ids = [item['id'] for item in memories]
        placeholders = ', '.join('?' for _ in ids)
        evidence_rows = conn.execute(
            f'''
            SELECT e.memory_id, e.post_id, e.quote, p.title AS post_title
            FROM companion_memory_evidence e
            JOIN companion_memories m ON m.id = e.memory_id
            JOIN posts p ON p.id = e.post_id
            WHERE e.memory_id IN ({placeholders}) AND m.user_id = ? AND {scope_sql}
            ORDER BY e.id DESC
            ''',
            (*ids, user_id, *scope_params),
        ).fetchall()

    grouped = {memory_id: [] for memory_id in ids}
    for row in evidence_rows:
        items = grouped[row['memory_id']]
        if len(items) < 4:
            items.append(dict(row))
    for memory in memories:
        memory['evidence'] = grouped[memory['id']]
        for evidence in memory['evidence']:
            evidence['url'] = f"/post/{evidence['post_id']}"
    return memories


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
            _mark_profile_stale(conn, user_id)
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
        try:
            conn.execute(
                "UPDATE companion_user_assertions SET status = 'superseded', updated_at = CURRENT_TIMESTAMP WHERE memory_id = ? AND user_id = ?",
                (memory_id, user_id),
            )
        except sqlite3.OperationalError:
            pass
        cursor = conn.execute('DELETE FROM companion_memories WHERE id = ?', (memory_id,))
        if cursor.rowcount:
            _mark_profile_stale(conn, user_id)
    return cursor.rowcount > 0
