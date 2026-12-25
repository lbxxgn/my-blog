"""伴侣自进化 Agentic 记忆：结构化长期记忆、混合召回、变更审计日志与气泡反馈。

与早期基于文章观察的 ``companion_memories`` / ``companion_user_assertions`` 并存：
- 本模块存储的是聊天中形成的事实、近况事件、关系共同记忆、相处经验（style）以及用户主动记/忘的内容；
- 跨会话共享（不按单个 conversation_id 隔离），通过词法 + 向量（可选）+ 重要度混合排序召回；
- 用户主动忘掉的内容写入 ``forget`` 日志作为“墓碑”，后台自动反思不得再把它加回来。
"""

import json
import math
from array import array
from datetime import timedelta

from .db import get_db_context

__all__ = [
    'AGENT_MEMORY_CATEGORIES',
    'AGENT_MEMORY_CATEGORY_LABELS',
    'add_agent_memory',
    'update_agent_memory',
    'archive_agent_memory',
    'get_agent_memory',
    'list_agent_memories',
    'list_agent_memory_logs',
    'list_user_forget_tombstones',
    'is_user_forgotten',
    'recall_agent_memories',
    'touch_agent_memories_used',
    'list_style_examples',
    'find_forget_matches',
    'set_companion_message_feedback',
    'update_companion_message_reply',
    'add_agent_memory_note',
]

AGENT_MEMORY_CATEGORIES = {'fact', 'event', 'preference', 'relationship', 'style'}
AGENT_MEMORY_CATEGORY_LABELS = {
    'fact': '关于你',
    'event': '近况与计划',
    'preference': '喜好与雷点',
    'relationship': '我们的共同记忆',
    'style': '相处经验',
}
AGENT_MEMORY_SOURCES = {'chat_auto', 'agent_tool', 'feedback', 'manual', 'reflection', 'chat_explicit'}

_PUBLIC_COLUMNS = (
    'id, user_id, category, content, keywords, salience, pinned, status, superseded_by, '
    'source, conversation_id, evidence_quote, example_user, example_reply, '
    'embedding_model, hit_count, last_used_at, last_confirmed_at, created_at, updated_at'
)


def _clean(value, limit=300):
    text = ' '.join(str(value or '').split()).strip()
    return text[:limit]


def _clamp_salience(value, default=5):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(number, 1), 10)


def _pack_vector(vector):
    if not vector or not isinstance(vector, (list, tuple)):
        return None
    try:
        floats = [float(item) for item in vector[:4096]]
    except (TypeError, ValueError):
        return None
    if not floats:
        return None
    return array('f', floats).tobytes()


def _unpack_vector(blob):
    if not blob:
        return []
    arr = array('f')
    arr.frombytes(bytes(blob))
    return list(arr)


def _cosine(a, b):
    if not a or not b or len(a) != len(b):
        return None
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if not na or not nb:
        return None
    return dot / (math.sqrt(na) * math.sqrt(nb))


def _bigrams(text):
    """中英文混合特征：中文连续字符 2-gram + 英文/数字词，用于轻量词法召回。"""
    import re
    text = str(text or '').lower()
    words = re.findall(r'[a-z0-9]{2,}', text)
    cjk_runs = re.findall(r'[\u4e00-\u9fff]+', text)
    grams = set(words)
    for run in cjk_runs:
        if len(run) == 1:
            grams.add(run)
        for i in range(len(run) - 1):
            grams.add(run[i:i + 2])
    return grams


def _lexical_overlap(query_terms, doc_text):
    if not query_terms:
        return 0.0
    doc_terms = _bigrams(doc_text)
    if not doc_terms:
        return 0.0
    inter = len(query_terms & doc_terms)
    return inter / max(1.0, min(len(query_terms), len(doc_terms)))


def _recent_iso(date_from, days=90):
    return (date_from - timedelta(days=days)).isoformat(timespec='seconds')


def _row_to_dict(row, include_vector=False):
    if row is None:
        return None
    keys = row.keys() if hasattr(row, 'keys') else []
    data = {k: row[k] for k in keys if k != 'embedding' and k != 'embedding_bytes'}
    if 'pinned' in data:
        data['pinned'] = bool(data['pinned'])
    data.setdefault('category_label', AGENT_MEMORY_CATEGORY_LABELS.get(data.get('category'), data.get('category', '')))
    if include_vector and 'embedding' in keys:
        data['_vector'] = _unpack_vector(row['embedding'])
    return data


def add_agent_memory(user_id, category, content, salience=5, pinned=False, source='chat_auto',
                     conversation_id=None, evidence_quote='', keywords='',
                     example_user='', example_reply='', embedding=None, embedding_model='',
                     actor='agent', reason=''):
    category = str(category or '').strip()
    if category not in AGENT_MEMORY_CATEGORIES:
        raise ValueError('无效的记忆分类')
    content = _clean(content, 300)
    if not content:
        raise ValueError('记忆内容不能为空')
    source = source if source in AGENT_MEMORY_SOURCES else 'chat_auto'
    salience = _clamp_salience(salience)
    vector_blob = _pack_vector(embedding)

    with get_db_context() as conn:
        existing = conn.execute(
            '''
            SELECT id, salience, pinned, example_user, example_reply
            FROM companion_agent_memories
            WHERE user_id = ? AND category = ? AND content = ? AND status = 'active'
            ORDER BY id DESC LIMIT 1
            ''',
            (user_id, category, content),
        ).fetchone()
        if existing:
            mem_id = existing['id']
            new_salience = max(existing['salience'] or 5, salience)
            new_pinned = max(existing['pinned'] or 0, int(bool(pinned)))
            ex_user = example_user.strip()[:300] if example_user else (existing['example_user'] or '')
            ex_reply = example_reply.strip()[:600] if example_reply else (existing['example_reply'] or '')
            conn.execute(
                '''
                UPDATE companion_agent_memories
                SET salience = ?, pinned = ?, example_user = ?, example_reply = ?,
                    last_confirmed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND user_id = ?
                ''',
                (new_salience, new_pinned, ex_user, ex_reply, mem_id, user_id),
            )
            return mem_id, False

        cursor = conn.execute(
            '''
            INSERT INTO companion_agent_memories (
                user_id, category, content, keywords, salience, pinned, source,
                conversation_id, evidence_quote, example_user, example_reply,
                embedding, embedding_model
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                user_id, category, content, _clean(keywords, 120), salience, int(bool(pinned)),
                source, conversation_id, _clean(evidence_quote, 300),
                (example_user or '').strip()[:300], (example_reply or '').strip()[:600],
                vector_blob, (embedding_model or '')[:80] if vector_blob else '',
            ),
        )
        mem_id = cursor.lastrowid
        conn.execute(
            '''
            INSERT INTO companion_agent_memory_logs (user_id, memory_id, action, actor, content, reason)
            VALUES (?, ?, 'add', ?, ?, ?)
            ''',
            (user_id, mem_id, actor, content, _clean(reason, 240)),
        )
    return mem_id, True


def update_agent_memory(user_id, memory_id, content=None, category=None, salience=None,
                        pinned=None, embedding=None, embedding_model='',
                        actor='agent', reason=''):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT id, content, category, salience, pinned FROM companion_agent_memories '
            'WHERE id = ? AND user_id = ?',
            (memory_id, user_id),
        ).fetchone()
        if not row:
            return None
        updates = []
        params = []
        if content is not None:
            new_content = _clean(content, 300)
            if not new_content:
                raise ValueError('记忆内容不能为空')
            updates.append('content = ?')
            params.append(new_content)
            vector_blob = _pack_vector(embedding)
            updates.extend(['embedding = ?', 'embedding_model = ?'])
            params.extend([vector_blob, (embedding_model or '')[:80] if vector_blob else ''])
        if category is not None:
            category = str(category).strip()
            if category not in AGENT_MEMORY_CATEGORIES:
                raise ValueError('无效的记忆分类')
            updates.append('category = ?')
            params.append(category)
        if salience is not None:
            updates.append('salience = ?')
            params.append(_clamp_salience(salience, row['salience'] or 5))
        if pinned is not None:
            updates.append('pinned = ?')
            params.append(int(bool(pinned)))
        if not updates:
            return _row_to_dict(row)
        updates.extend(['last_confirmed_at = CURRENT_TIMESTAMP', 'updated_at = CURRENT_TIMESTAMP'])
        params.extend((memory_id, user_id))
        conn.execute(
            f"UPDATE companion_agent_memories SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
            params,
        )
        fresh = conn.execute(
            f'SELECT {_PUBLIC_COLUMNS} FROM companion_agent_memories WHERE id = ?',
            (memory_id,),
        ).fetchone()
        conn.execute(
            '''
            INSERT INTO companion_agent_memory_logs (user_id, memory_id, action, actor, content, reason)
            VALUES (?, ?, 'update', ?, ?, ?)
            ''',
            (user_id, memory_id, actor, fresh['content'], _clean(reason or f'原内容：{row["content"]}', 240)),
        )
        return _row_to_dict(fresh)


def archive_agent_memory(user_id, memory_id, reason='', actor='user', superseded_by=None):
    """归档（忘掉）一条记忆。actor='user' 时写入 forget 日志，作为禁止自动复活的墓碑。"""
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT content, status FROM companion_agent_memories WHERE id = ? AND user_id = ?',
            (memory_id, user_id),
        ).fetchone()
        if not row:
            return False
        status = 'superseded' if superseded_by else 'archived'
        conn.execute(
            '''
            UPDATE companion_agent_memories
            SET status = ?, superseded_by = ?, pinned = 0, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            ''',
            (status, superseded_by, memory_id, user_id),
        )
        action = 'forget' if (actor == 'user' or status == 'superseded' and actor == 'user') else 'archive'
        conn.execute(
            '''
            INSERT INTO companion_agent_memory_logs (user_id, memory_id, action, actor, content, reason)
            VALUES (?, ?, ?, ?, ?, ?)
            ''',
            (user_id, memory_id, action, actor, row['content'], _clean(reason, 240)),
        )
    return True


def get_agent_memory(user_id, memory_id):
    with get_db_context() as conn:
        row = conn.execute(
            f'SELECT {_PUBLIC_COLUMNS} FROM companion_agent_memories WHERE id = ? AND user_id = ?',
            (memory_id, user_id),
        ).fetchone()
    return _row_to_dict(row)


def list_agent_memories(user_id, status='active', category=None, limit=100):
    limit = min(max(int(limit or 100), 1), 500)
    conditions = ['user_id = ?']
    params = [user_id]
    if status:
        if isinstance(status, (list, tuple, set)):
            statuses = list(status)
            conditions.append(f"status IN ({', '.join('?' for _ in statuses)})")
            params.extend(statuses)
        else:
            conditions.append('status = ?')
            params.append(status)
    if category:
        categories = [category] if isinstance(category, str) else list(category)
        conditions.append(f"category IN ({', '.join('?' for _ in categories)})")
        params.extend(categories)
    params.append(limit)
    with get_db_context() as conn:
        rows = conn.execute(
            f'''
            SELECT {_PUBLIC_COLUMNS} FROM companion_agent_memories
            WHERE {' AND '.join(conditions)}
            ORDER BY pinned DESC, updated_at DESC, id DESC
            LIMIT ?
            ''',
            params,
        ).fetchall()
    return [_row_to_dict(row) for row in rows]


def list_agent_memory_logs(user_id, limit=40):
    limit = min(max(int(limit or 40), 1), 200)
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT l.id, l.memory_id, l.action, l.actor, l.content, l.reason, l.created_at,
                   m.category, m.status AS memory_status
            FROM companion_agent_memory_logs l
            LEFT JOIN companion_agent_memories m ON m.id = l.memory_id
            WHERE l.user_id = ?
            ORDER BY l.id DESC LIMIT ?
            ''',
            (user_id, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def list_user_forget_tombstones(user_id, limit=200):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT content FROM companion_agent_memory_logs
            WHERE user_id = ? AND action = 'forget'
            ORDER BY id DESC LIMIT ?
            ''',
            (user_id, limit),
        ).fetchall()
    return [row['content'] for row in rows if row['content']]


def is_user_forgotten(user_id, content):
    content = _clean(content, 300)
    if not content:
        return False
    content_terms = _bigrams(content)
    for tomb in list_user_forget_tombstones(user_id):
        tomb_clean = _clean(tomb, 300)
        if not tomb_clean:
            continue
        if tomb_clean == content or (len(content) >= 8 and content in tomb_clean):
            return True
        if len(tomb_clean) >= 8 and tomb_clean in content:
            return True
        if len(content) >= 10 and _lexical_overlap(content_terms, tomb_clean) >= 0.72:
            return True
    return False


def recall_agent_memories(user_id, query, limit=8, query_vector=None, categories=None, min_score=0.14):
    """词法 + 向量（可选）+ 重要度/置顶的混合召回。返回排序后的记忆字典（不含向量字节）。"""
    limit = min(max(int(limit or 8), 1), 30)
    conditions = ["user_id = ?", "status = 'active'"]
    params = [user_id]
    if categories:
        cats = [c for c in categories if c in AGENT_MEMORY_CATEGORIES]
        if not cats:
            return []
        conditions.append(f"category IN ({', '.join('?' for _ in cats)})")
        params.extend(cats)
    with get_db_context() as conn:
        rows = conn.execute(
            f'SELECT {_PUBLIC_COLUMNS}, embedding FROM companion_agent_memories '
            f"WHERE {' AND '.join(conditions)} "
            'ORDER BY pinned DESC, updated_at DESC LIMIT 800',
            params,
        ).fetchall()

    query_terms = _bigrams(query or '')
    scored = []
    for row in rows:
        data = _row_to_dict(row)
        text_for_lex = row['content'] + ' ' + (row['keywords'] or '')
        lex = _lexical_overlap(query_terms, text_for_lex) if query_terms else 0.0
        cos = None
        if query_vector:
            cos = _cosine(query_vector, _unpack_vector(row['embedding']))
        pinned = bool(data['pinned'])
        base_bonus = 0.16 * ((data['salience'] or 5) / 10.0) + (0.35 if pinned else 0.0)
        if cos is not None:
            score = 0.45 * lex + 0.2 * max(0.0, cos) + base_bonus
            relevant = lex > 0.03 or cos >= 0.28
        else:
            score = 0.8 * lex + base_bonus
            relevant = lex >= 0.12
        data['score'] = round(score, 4)
        if pinned:
            scored.append(data)
        elif (relevant or cos is not None) and score >= min_score:
            scored.append(data)
    scored.sort(
        key=lambda item: (item['score'], item['pinned'], item['salience'], item['updated_at'] or ''),
        reverse=True,
    )
    return scored[:limit]


def touch_agent_memories_used(user_id, memory_ids):
    ids = []
    for mid in memory_ids or []:
        try:
            val = int(mid)
        except (TypeError, ValueError):
            continue
        if val > 0 and val not in ids:
            ids.append(val)
    if not ids:
        return 0
    placeholders = ', '.join('?' for _ in ids)
    with get_db_context() as conn:
        cursor = conn.execute(
            f'''
            UPDATE companion_agent_memories
            SET hit_count = hit_count + 1, last_used_at = CURRENT_TIMESTAMP
            WHERE user_id = ? AND id IN ({placeholders})
            ''',
            [user_id, *ids],
        )
    return cursor.rowcount or 0


def list_style_examples(user_id, limit=3):
    """取被用户点赞（或作为好例子写入）的具体对话范本，供动态 few-shot 语感参考。"""
    with get_db_context() as conn:
        rows = conn.execute(
            f'''
            SELECT {_PUBLIC_COLUMNS} FROM companion_agent_memories
            WHERE user_id = ? AND status = 'active' AND category = 'style'
              AND example_user != '' AND example_reply != ''
            ORDER BY pinned DESC, updated_at DESC, id DESC LIMIT ?
            ''',
            (user_id, min(max(int(limit or 3), 1), 10)),
        ).fetchall()
    return [_row_to_dict(row) for row in rows]


def find_forget_matches(user_id, query, limit=5):
    """为“忘掉关于 X 的事”找到用户最可能指的记忆，只返回高置信匹配。"""
    query = _clean(query, 200)
    if not query:
        return []
    query_terms = _bigrams(query)
    rows = list_agent_memories(user_id, status='active', limit=500)
    matches = []
    for item in rows:
        content = item['content']
        lex = _lexical_overlap(query_terms, content)
        substring = query in content or (len(query) >= 2 and content in query)
        if substring or lex >= 0.3:
            matches.append((1.0 if substring else lex, item))
    matches.sort(key=lambda pair: (pair[0], pair[1]['salience']), reverse=True)
    return [item for _, item in matches[:limit]]


def set_companion_message_feedback(user_id, message_id, feedback):
    feedback = str(feedback or '').strip().lower()
    if feedback not in ('', 'up', 'down'):
        raise ValueError('无效的反馈类型')
    from .companion import _message_dict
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
    from .companion import _message_dict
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


def add_agent_memory_note(user_id, content, actor='agent', reason=''):
    """写入一条伴侣内心手记（只进审计日志供用户查看，不作为事实自动回注对话，防止自我回声强化）。"""
    content = _clean(content, 200)
    if not content:
        return None
    with get_db_context() as conn:
        cursor = conn.execute(
            """
            INSERT INTO companion_agent_memory_logs (user_id, memory_id, action, actor, content, reason)
            VALUES (?, NULL, 'inner_note', ?, ?, ?)
            """,
            (user_id, actor, content, _clean(reason, 200)),
        )
        return cursor.lastrowid
