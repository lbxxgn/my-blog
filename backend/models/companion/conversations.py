"""个人伴侣：设置、长期线索、完整画像、连续对话、决策卡片与月度回顾。 - conversations"""

import json
from ..db import get_db_context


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
