"""伴侣 Agentic 长期记忆、混合召回、审计日志与气泡反馈。 - feedback"""

import json
from ..db import get_db_context


def set_companion_message_feedback(user_id, message_id, feedback):
    feedback = str(feedback or '').strip().lower()
    if feedback not in ('', 'up', 'down'):
        raise ValueError('无效的反馈类型')
    from ..companion import _message_dict
    with get_db_context() as conn:
        row = conn.execute(
            '''
            SELECT m.id FROM companion_messages m
            JOIN companion_conversations c ON c.id = m.conversation_id
            WHERE m.id = ? AND c.user_id = ?
            ''',
            (message_id, user_id),
        ).fetchone()
        if not row:
            return None
        conn.execute(
            'UPDATE companion_messages SET feedback = ? WHERE id = ?',
            (feedback, message_id),
        )
        fresh = conn.execute('SELECT * FROM companion_messages WHERE id = ?', (message_id,)).fetchone()
    return _message_dict(fresh)


def update_companion_message_reply(user_id, message_id, content, meta_patch=None):
    content = (content or '').strip()
    if not content:
        raise ValueError('回复内容不能为空')
    from ..companion import _message_dict
    with get_db_context() as conn:
        row = conn.execute(
            '''
            SELECT m.* FROM companion_messages m
            JOIN companion_conversations c ON c.id = m.conversation_id
            WHERE m.id = ? AND c.user_id = ?
            ''',
            (message_id, user_id),
        ).fetchone()
        if not row:
            return None
        try:
            meta = json.loads(row['meta_json'] or '{}')
        except (TypeError, ValueError):
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        meta.update(meta_patch or {})
        conn.execute(
            'UPDATE companion_messages SET content = ?, meta_json = ? WHERE id = ?',
            (content[:4000], json.dumps(meta, ensure_ascii=False), message_id),
        )
        fresh = conn.execute('SELECT * FROM companion_messages WHERE id = ?', (message_id,)).fetchone()
    return _message_dict(fresh)
