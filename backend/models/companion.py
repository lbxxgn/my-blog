"""个人伴侣的设置、长期线索、完整画像、连续对话、决策卡片与月度回顾。"""

import json
import re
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
    'get_profile_memory_material',
    'get_companion_profile',
    'request_companion_profile',
    'mark_companion_profile_running',
    'complete_companion_profile',
    'fail_companion_profile',
    'create_companion_decision',
    'get_companion_decision',
    'list_companion_decisions',
    'list_companion_decisions_for_context',
    'update_companion_decision',
    'delete_companion_decision',
    'build_companion_scope',
    'list_companion_profile_versions',
]

MEMORY_KINDS = {'experience', 'preference', 'theme', 'pattern', 'change'}
MEMORY_STATUSES = {'candidate', 'confirmed', 'rejected', 'outdated'}


def _int_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value or '[]')
        except json.JSONDecodeError:
            return []
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if isinstance(item, bool):
            continue
        try:
            number = int(item)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in result:
            result.append(number)
        if len(result) >= 500:
            break
    return result


def get_companion_settings(user_id):
    defaults = {
        'enabled': False,
        'include_private': False,
        'include_unpublished': False,
        'proactive_enabled': True,
        'excluded_category_ids': [],
        'excluded_tag_ids': [],
        'persona_prompt': '',
        'chat_thinking_level': 'auto',
        'chat_model': '',
    }
    try:
        with get_db_context() as conn:
            row = conn.execute(
                'SELECT * FROM companion_settings WHERE user_id = ?',
                (user_id,),
            ).fetchone()
    except sqlite3.OperationalError:
        return dict(defaults)
    if not row:
        return dict(defaults)
    result = {
        key: bool(row[key]) for key in ('enabled', 'include_private', 'include_unpublished')
    }
    keys = set(row.keys())
    result['excluded_category_ids'] = (
        _int_list(row['excluded_category_ids_json']) if 'excluded_category_ids_json' in keys else [])
    result['excluded_tag_ids'] = (
        _int_list(row['excluded_tag_ids_json']) if 'excluded_tag_ids_json' in keys else [])
    result['proactive_enabled'] = (
        bool(row['proactive_enabled']) if 'proactive_enabled' in keys else True)
    thinking_level = row['chat_thinking_level'] if 'chat_thinking_level' in keys else 'auto'
    result['chat_thinking_level'] = (
        thinking_level if thinking_level in ('auto', 'off', 'low', 'high', 'max') else 'auto')
    result['persona_prompt'] = (row['persona_prompt'] or '') if 'persona_prompt' in keys else ''
    result['chat_model'] = (row['chat_model'] or '').strip() if 'chat_model' in keys else ''
    return result


def update_companion_settings(user_id, enabled=False, include_private=False,
                              include_unpublished=False, excluded_category_ids=None,
                              excluded_tag_ids=None, proactive_enabled=None,
                              persona_prompt=None, chat_thinking_level=None, chat_model=None):
    current = get_companion_settings(user_id)
    excluded_categories = _int_list(
        current['excluded_category_ids'] if excluded_category_ids is None else excluded_category_ids)
    excluded_tags = _int_list(
        current['excluded_tag_ids'] if excluded_tag_ids is None else excluded_tag_ids)
    proactive_value = (
        current.get('proactive_enabled', True) if proactive_enabled is None else bool(proactive_enabled))
    extra_updates = {}
    if persona_prompt is not None:
        if not isinstance(persona_prompt, str) or len(persona_prompt.strip()) > 1500:
            raise ValueError('人设提示不能超过 1500 字')
        extra_updates['persona_prompt'] = persona_prompt.strip()
    if chat_thinking_level is not None:
        level = str(chat_thinking_level).strip().lower()
        if level not in ('auto', 'off', 'low', 'high', 'max'):
            raise ValueError('无效的思考强度档位')
        extra_updates['chat_thinking_level'] = level
    if chat_model is not None:
        model_name = str(chat_model).strip()
        if len(model_name) > 120 or any(ch in model_name for ch in '\n\r'):
            raise ValueError('模型名称格式不正确')
        extra_updates['chat_model'] = model_name

    with get_db_context() as conn:
        conn.execute(
            '''
            INSERT INTO companion_settings (
                user_id, enabled, include_private, include_unpublished,
                excluded_category_ids_json, excluded_tag_ids_json, proactive_enabled
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                enabled = excluded.enabled,
                include_private = excluded.include_private,
                include_unpublished = excluded.include_unpublished,
                excluded_category_ids_json = excluded.excluded_category_ids_json,
                excluded_tag_ids_json = excluded.excluded_tag_ids_json,
                proactive_enabled = excluded.proactive_enabled,
                updated_at = CURRENT_TIMESTAMP
            ''',
            (
                user_id, int(enabled), int(include_private), int(include_unpublished),
                json.dumps(excluded_categories), json.dumps(excluded_tags),
                int(proactive_value),
            ),
        )
        for column, value in extra_updates.items():
            conn.execute(
                f'UPDATE companion_settings SET {column} = ? WHERE user_id = ?',
                (value, user_id),
            )
        _mark_profile_stale(conn, user_id)
    return get_companion_settings(user_id)


def build_companion_scope(user_id, settings, longterm=False, prefix=''):
    """生成统一的文章读取条件与参数；长期理解额外排除指定来源。"""
    if prefix and not re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]*\.', prefix):
        raise ValueError('无效的 SQL 表别名')
    column = lambda name: f'{prefix}{name}'
    conditions = [
        f"{column('post_type')} = 'blog'",
        f"{column('type')} IN ('post', 'note')",
        f'{column("deleted_at")} IS NULL',
    ]
    params = []
    if not settings.get('include_unpublished'):
        conditions.append(f'{column("is_published")} = 1')
    if not settings.get('include_private'):
        conditions.append(f"{column('access_level')} = 'public'")

    if longterm:
        conditions.append(
            f'NOT EXISTS (SELECT 1 FROM companion_excluded_posts cep '
            f'WHERE cep.post_id = {column("id")} AND cep.user_id = ?)'
        )
        params.append(user_id)
        conditions.append(
            f'NOT EXISTS (SELECT 1 FROM companion_observation_posts cop '
            f'WHERE cop.post_id = {column("id")} AND cop.user_id = ? AND cop.status = \'noise\')'
        )
        params.append(user_id)
        category_ids = _int_list(settings.get('excluded_category_ids'))
        if category_ids:
            placeholders = ', '.join('?' for _ in category_ids)
            conditions.append(
                f"({column('category_id')} IS NULL OR {column('category_id')} NOT IN ({placeholders}))"
            )
            params.extend(category_ids)
        tag_ids = _int_list(settings.get('excluded_tag_ids'))
        if tag_ids:
            placeholders = ', '.join('?' for _ in tag_ids)
            conditions.append(
                f'NOT EXISTS (SELECT 1 FROM post_tags cpt '
                f'WHERE cpt.post_id = {column("id")} AND cpt.tag_id IN ({placeholders}))'
            )
            params.extend(tag_ids)
    return conditions, params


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
    raw_meta = message.pop('meta_json', '{}') or '{}'
    try:
        meta = json.loads(raw_meta)
        message['meta'] = meta if isinstance(meta, dict) else {}
    except (TypeError, json.JSONDecodeError):
        message['meta'] = {}
    if not message.get('kind'):
        message['kind'] = 'message'
    return message


def add_companion_message(conversation_id, role, content, sources=None, kind='message', meta=None):
    if role not in {'user', 'assistant'}:
        raise ValueError('无效的消息角色')
    if kind not in {'message', 'milestone', 'proactive'}:
        raise ValueError('无效的消息类型')
    content = (content or '').strip()
    if not content:
        raise ValueError('消息不能为空')
    sources_json = json.dumps(sources or [], ensure_ascii=False)
    meta_json = json.dumps(meta or {}, ensure_ascii=False)
    with get_db_context() as conn:
        cursor = conn.execute(
            '''
            INSERT INTO companion_messages (conversation_id, role, content, sources_json, kind, meta_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ''',
            (conversation_id, role, content, sources_json, kind, meta_json),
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


def _profile_dict(row, user_id=None):
    if not row:
        return {
            'user_id': user_id,
            'status': 'empty',
            'content': '',
            'sources': [],
            'source_count': 0,
            'decision_count': 0,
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
                               paragraphs=None, change_summary=None, trigger_summary=''):
    paragraphs = paragraphs or []
    change_summary = change_summary or []
    with get_db_context() as conn:
        conn.execute(
            '''
            INSERT INTO companion_profile (
                user_id, status, content, sources_json, source_count, decision_count,
                source_signature, is_stale, model, tokens_used,
                paragraphs_json, change_summary_json
            ) VALUES (?, 'ready', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                status = 'ready',
                content = excluded.content,
                sources_json = excluded.sources_json,
                source_count = excluded.source_count,
                decision_count = excluded.decision_count,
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


DECISION_STATUSES = {'exploring', 'decided', 'reviewed'}


def _json_value(value, fallback):
    try:
        return json.loads(value or '')
    except (TypeError, json.JSONDecodeError):
        return fallback


def _decision_dict(row):
    decision = dict(row)
    decision['options'] = _json_value(decision.pop('options_json', '[]'), [])
    decision['analysis'] = _json_value(decision.pop('analysis_json', '{}'), {})
    decision['sources'] = _json_value(decision.pop('sources_json', '[]'), [])
    decision['blind_analysis'] = _json_value(decision.pop('blind_analysis_json', '{}'), {})
    decision.setdefault('falsifier_signal', '')
    decision.setdefault('prediction_confidence', 50)
    decision.setdefault('perspective_diff', '')
    return decision


def create_companion_decision(user_id, data):
    confidence = min(max(int(data.get('prediction_confidence', 50) or 50), 0), 100)
    with get_db_context() as conn:
        cursor = conn.execute(
            '''
            INSERT INTO companion_decisions (
                user_id, title, situation, options_json, status, analysis_json,
                sources_json, expected_outcome, risks, review_at, model, tokens_used,
                falsifier_signal, prediction_confidence, blind_analysis_json, perspective_diff
            ) VALUES (?, ?, ?, ?, 'exploring', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                user_id,
                data['title'],
                data['situation'],
                json.dumps(data['options'], ensure_ascii=False),
                json.dumps(data['analysis'], ensure_ascii=False),
                json.dumps(data.get('sources', []), ensure_ascii=False),
                data.get('expected_outcome', ''),
                data.get('risks', ''),
                data.get('review_at', ''),
                data.get('model'),
                data.get('tokens_used', 0),
                data.get('falsifier_signal', ''),
                confidence,
                json.dumps(data.get('blind_analysis', {}), ensure_ascii=False),
                data.get('perspective_diff', ''),
            ),
        )
        decision_id = cursor.lastrowid
        _mark_profile_stale(conn, user_id)
    return get_companion_decision(user_id, decision_id)


def get_companion_decision(user_id, decision_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_decisions WHERE id = ? AND user_id = ?',
            (decision_id, user_id),
        ).fetchone()
    return _decision_dict(row) if row else None


def list_companion_decisions(user_id, status=None, limit=50):
    conditions = ['user_id = ?']
    params = [user_id]
    if status:
        conditions.append('status = ?')
        params.append(status)
    params.append(min(max(int(limit), 1), 200))
    with get_db_context() as conn:
        rows = conn.execute(
            f'''
            SELECT * FROM companion_decisions
            WHERE {' AND '.join(conditions)}
            ORDER BY CASE status
                WHEN 'decided' THEN 0 WHEN 'exploring' THEN 1 ELSE 2 END,
                CASE WHEN review_at = '' THEN 1 ELSE 0 END,
                review_at, updated_at DESC, id DESC
            LIMIT ?
            ''',
            params,
        ).fetchall()
    return [_decision_dict(row) for row in rows]


def list_companion_decisions_for_context(user_id, limit=12):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT * FROM companion_decisions
            WHERE user_id = ? AND final_choice != ''
            ORDER BY CASE WHEN outcome != '' THEN 0 ELSE 1 END,
                     COALESCE(reviewed_at, updated_at) DESC, id DESC
            LIMIT ?
            ''',
            (user_id, limit),
        ).fetchall()
    return [_decision_dict(row) for row in rows]


def update_companion_decision(user_id, decision_id, data):
    allowed = {
        'title', 'situation', 'final_choice', 'choice_reason', 'expected_outcome',
        'risks', 'review_at', 'outcome', 'outcome_reflection', 'outcome_insight',
        'review_error', 'reviewed_at', 'status', 'falsifier_signal',
        'prediction_confidence', 'perspective_diff',
    }
    updates = []
    params = []
    for key, value in data.items():
        if key in allowed:
            updates.append(f'{key} = ?')
            params.append(value)
    if 'status' in data and data['status'] not in DECISION_STATUSES:
        raise ValueError('无效的决策状态')
    if not updates:
        return False
    updates.append('updated_at = CURRENT_TIMESTAMP')
    params.extend((decision_id, user_id))
    with get_db_context() as conn:
        cursor = conn.execute(
            f"UPDATE companion_decisions SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
            params,
        )
        if cursor.rowcount:
            _mark_profile_stale(conn, user_id)
    return cursor.rowcount > 0


def delete_companion_decision(user_id, decision_id):
    with get_db_context() as conn:
        cursor = conn.execute(
            'DELETE FROM companion_decisions WHERE id = ? AND user_id = ?',
            (decision_id, user_id),
        )
        if cursor.rowcount:
            _mark_profile_stale(conn, user_id)
    return cursor.rowcount > 0
