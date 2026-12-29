"""个人伴侣：设置、完整画像、连续对话、决策卡片与月度回顾。 - conversations"""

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
        row = conn.execute(
            '''
            SELECT * FROM companion_conversations
            WHERE user_id = ? AND post_id IS NULL AND COALESCE(is_archived, 0) = 0
            ORDER BY updated_at DESC, id DESC LIMIT 1
            ''',
            (user_id,),
        ).fetchone()
        if row:
            return dict(row)
        cur = conn.execute(
            '''
            INSERT INTO companion_conversations (user_id, post_id, title)
            VALUES (?, NULL, '和自己聊聊')
            ''',
            (user_id,),
        )
        row = conn.execute(
            'SELECT * FROM companion_conversations WHERE id = ?',
            (cur.lastrowid,),
        ).fetchone()
    return dict(row)


def get_general_conversation(user_id):
    with get_db_context() as conn:
        row = conn.execute(
            '''
            SELECT * FROM companion_conversations
            WHERE user_id = ? AND post_id IS NULL AND COALESCE(is_archived, 0) = 0
            ORDER BY updated_at DESC, id DESC LIMIT 1
            ''',
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


DEFAULT_THREAD_TITLES = ('和自己聊聊', '新对话')


def list_general_conversations(user_id, include_archived=False, limit=50):
    cond = "user_id = ? AND post_id IS NULL"
    params = [user_id]
    if not include_archived:
        cond += " AND COALESCE(is_archived, 0) = 0"
    limit = min(max(int(limit or 50), 1), 200)
    with get_db_context() as conn:
        rows = conn.execute(
            f'''
            SELECT c.*,
                   (SELECT COUNT(*) FROM companion_messages m WHERE m.conversation_id = c.id) AS message_count,
                   (SELECT content FROM companion_messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message
            FROM companion_conversations c
            WHERE {cond}
            ORDER BY c.updated_at DESC, c.id DESC LIMIT ?
            ''',
            (*params, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def create_general_conversation(user_id, title='新对话'):
    clean = str(title or '').strip()[:60] or '新对话'
    with get_db_context() as conn:
        cur = conn.execute(
            'INSERT INTO companion_conversations (user_id, post_id, title, is_archived) VALUES (?, NULL, ?, 0)',
            (user_id, clean),
        )
        row = conn.execute('SELECT * FROM companion_conversations WHERE id = ?', (cur.lastrowid,)).fetchone()
    return dict(row)


def update_general_conversation(user_id, conversation_id, title=None, is_archived=None):
    conv = get_companion_conversation(user_id, conversation_id)
    if not conv or conv.get('post_id') is not None:
        return None
    updates, params = [], []
    if title is not None:
        clean = str(title).strip()[:60]
        if not clean:
            raise ValueError('对话标题不能为空')
        updates.append('title = ?')
        params.append(clean)
    if is_archived is not None:
        updates.append('is_archived = ?')
        params.append(1 if is_archived else 0)
    if updates:
        params.extend([conversation_id, user_id])
        with get_db_context() as conn:
            conn.execute(
                f"UPDATE companion_conversations SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
                params,
            )
    return get_companion_conversation(user_id, conversation_id)


def auto_title_general_conversation(user_id, conversation_id, message):
    conv = get_companion_conversation(user_id, conversation_id)
    if not conv or conv.get('post_id') is not None:
        return conv
    current = (conv.get('title') or '').strip()
    if current not in DEFAULT_THREAD_TITLES:
        return conv
    clean = ' '.join(str(message or '').split())[:24]
    if not clean:
        return conv
    with get_db_context() as conn:
        conn.execute(
            'UPDATE companion_conversations SET title = ? WHERE id = ? AND user_id = ?',
            (clean, conversation_id, user_id),
        )
    return get_companion_conversation(user_id, conversation_id)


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
