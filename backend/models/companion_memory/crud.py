"""伴侣 Agentic 长期记忆、混合召回、审计日志与气泡反馈。 - crud"""

import json
from ..db import get_db_context

from .common import (
    AGENT_MEMORY_CATEGORIES,
    AGENT_MEMORY_SOURCES,
    _PUBLIC_COLUMNS,
    _bigrams,
    _clamp_salience,
    _clean,
    _cosine,
    _fetch_full,
    _lexical_overlap,
    _log_change,
    _pack_vector,
    _parse_related,
    _row_to_dict,
    _unpack_vector,
)


def add_agent_memory(user_id, category, content, salience=5, pinned=False, source='chat_auto',
                     conversation_id=None, evidence_quote='', keywords='',
                     example_user='', example_reply='', embedding=None, embedding_model='',
                     actor='agent', reason='', condition='', related_ids=None, batch_id=''):
    category = str(category or '').strip()
    if category not in AGENT_MEMORY_CATEGORIES:
        raise ValueError('无效的记忆分类')
    content = _clean(content, 300)
    if not content:
        raise ValueError('记忆内容不能为空')
    source = source if source in AGENT_MEMORY_SOURCES else 'chat_auto'
    salience = _clamp_salience(salience)
    vector_blob = _pack_vector(embedding)
    cond_text = _clean(condition, 80)
    rel_ids = [i for i in (related_ids or []) if isinstance(i, int) and i > 0][:12]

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
                    condition = CASE WHEN condition = '' THEN ? ELSE condition END,
                    last_confirmed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND user_id = ?
                ''',
                (new_salience, new_pinned, ex_user, ex_reply, cond_text, mem_id, user_id),
            )
            return mem_id, False

        cursor = conn.execute(
            '''
            INSERT INTO companion_agent_memories (
                user_id, category, content, keywords, salience, pinned, source,
                conversation_id, evidence_quote, example_user, example_reply,
                embedding, embedding_model, condition, related_ids
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                user_id, category, content, _clean(keywords, 120), salience, int(bool(pinned)),
                source, conversation_id, _clean(evidence_quote, 300),
                (example_user or '').strip()[:300], (example_reply or '').strip()[:600],
                vector_blob, (embedding_model or '')[:80] if vector_blob else '',
                cond_text, json.dumps(rel_ids, ensure_ascii=False),
            ),
        )
        mem_id = cursor.lastrowid
        after = _fetch_full(conn, user_id, mem_id)
        _log_change(conn, user_id, mem_id, 'add', actor, content, reason,
                    after=after, batch_id=batch_id)
    return mem_id, True


def update_agent_memory(user_id, memory_id, content=None, category=None, salience=None,
                        pinned=None, embedding=None, embedding_model='',
                        actor='agent', reason='', condition=None, related_ids=None, batch_id=''):
    with get_db_context() as conn:
        before = _fetch_full(conn, user_id, memory_id)
        if not before:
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
            params.append(_clamp_salience(salience, before['salience'] or 5))
        if pinned is not None:
            updates.append('pinned = ?')
            params.append(int(bool(pinned)))
        if condition is not None:
            updates.append('condition = ?')
            params.append(_clean(condition, 80))
        if related_ids is not None:
            updates.append('related_ids = ?')
            params.append(json.dumps(_parse_related(related_ids), ensure_ascii=False))
        if not updates:
            return before
        updates.extend(['last_confirmed_at = CURRENT_TIMESTAMP', 'updated_at = CURRENT_TIMESTAMP'])
        params.extend((memory_id, user_id))
        conn.execute(
            f"UPDATE companion_agent_memories SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
            params,
        )
        fresh = _fetch_full(conn, user_id, memory_id)
        _log_change(conn, user_id, memory_id, 'update', actor, fresh['content'],
                    reason or f'原内容：{before["content"]}', before=before, after=fresh, batch_id=batch_id)
        return fresh


def archive_agent_memory(user_id, memory_id, reason='', actor='user', superseded_by=None, batch_id=''):
    """归档一条记忆。actor='user' 时写入 forget 日志作为禁止自动复活的墓碑（时序替代请用 supersede_agent_memory）。"""
    with get_db_context() as conn:
        before = _fetch_full(conn, user_id, memory_id)
        if not before:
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
        action = 'forget' if actor == 'user' else ('supersede' if status == 'superseded' else 'archive')
        _log_change(conn, user_id, memory_id, action, actor, before['content'], reason,
                    before=before, after=_fetch_full(conn, user_id, memory_id), batch_id=batch_id)
    return True


def supersede_agent_memory(user_id, old_memory_id, new_content, category=None, salience=None,
                           source='reflection', condition=None, actor='reflector', reason='',
                           embedding=None, embedding_model='', evidence_quote='', batch_id=''):
    """非破坏性时序替代：写入新行作为当前有效记忆，旧行置为 superseded 并指向新行（保留历史）。"""
    new_content = _clean(new_content, 300)
    if not new_content:
        return None, False
    source = source if source in AGENT_MEMORY_SOURCES else 'reflection'
    vector_blob = _pack_vector(embedding)
    with get_db_context() as conn:
        old_before = _fetch_full(conn, user_id, old_memory_id)
        if not old_before or old_before['status'] != 'active':
            return None, False
        cat = (category or old_before['category']) if (category or old_before['category']) in AGENT_MEMORY_CATEGORIES else 'fact'
        sal = _clamp_salience(salience if salience is not None else old_before['salience'])
        cond_val = old_before.get('condition', '') if condition is None else _clean(condition, 80)
        cur = conn.execute(
            '''
            INSERT INTO companion_agent_memories (
                user_id, category, content, keywords, salience, pinned, source,
                conversation_id, evidence_quote, example_user, example_reply,
                embedding, embedding_model, condition, related_ids
            ) VALUES (?, ?, ?, '', ?, 0, ?, ?, ?, '', '', ?, ?, ?, ?)
            ''',
            (
                user_id, cat, new_content, sal, source, old_before.get('conversation_id'),
                _clean(evidence_quote, 300), vector_blob,
                (embedding_model or '')[:80] if vector_blob else '', cond_val,
                json.dumps(old_before.get('related_ids') or [], ensure_ascii=False),
            ),
        )
        new_id = cur.lastrowid
        conn.execute(
            '''
            UPDATE companion_agent_memories
            SET status = 'superseded', superseded_by = ?, pinned = 0, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            ''',
            (new_id, old_memory_id, user_id),
        )
        old_after = _fetch_full(conn, user_id, old_memory_id)
        _log_change(
            conn, user_id, old_memory_id, 'supersede', actor, new_content,
            reason or f'状态更新（原：{old_before["content"]}）',
            before=old_before, after=old_after,
            extra_snapshot={'created_ids': [new_id]}, batch_id=batch_id,
        )
    return new_id, True


def merge_agent_memory_evidence(user_id, memory_id, salience=None, evidence_quote='',
                                actor='reflector', reason='', batch_id=''):
    """近重复命中时真正强化旧条目：提升重要度、补充原话证据、刷新确认时间，不新建碎片。"""
    with get_db_context() as conn:
        before = _fetch_full(conn, user_id, memory_id)
        if not before or before['status'] != 'active':
            return None
        cur_sal = before['salience'] or 5
        target_sal = _clamp_salience(salience, cur_sal) if salience is not None else min(10, cur_sal + 1)
        target_sal = max(cur_sal, target_sal)
        new_ev = before.get('evidence_quote') or ''
        extra_ev = _clean(evidence_quote, 300)
        if extra_ev and extra_ev not in new_ev:
            new_ev = (extra_ev + '；' + new_ev)[:300]
        conn.execute(
            '''
            UPDATE companion_agent_memories
            SET salience = ?, evidence_quote = ?, last_confirmed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            ''',
            (target_sal, new_ev, memory_id, user_id),
        )
        fresh = _fetch_full(conn, user_id, memory_id)
        _log_change(conn, user_id, memory_id, 'reinforce', actor, fresh['content'],
                    reason or '命中近似记忆，合并强化已有条目', before=before, after=fresh, batch_id=batch_id)
        return fresh


def find_near_duplicate_memory(user_id, content, category=None, vector=None, limit=400):
    """单次查询完成近似重复检索（词法 ≥0.85 或向量余弦 ≥0.88），避免重复扫表。"""
    content = _clean(content, 300)
    if not content:
        return None
    terms = _bigrams(content)
    with get_db_context() as conn:
        rows = conn.execute(
            f'SELECT {_PUBLIC_COLUMNS}, embedding FROM companion_agent_memories '
            "WHERE user_id = ? AND status = 'active' "
            'ORDER BY pinned DESC, updated_at DESC LIMIT ?',
            (user_id, min(max(int(limit or 400), 50), 800)),
        ).fetchall()
    best = None
    best_score = 0.0
    for row in rows:
        if category and row['category'] != category:
            continue
        data = _row_to_dict(row)
        lex = _lexical_overlap(terms, row['content'])
        cos = _cosine(vector, _unpack_vector(row['embedding'])) if vector else None
        is_match = lex >= 0.85 or (cos is not None and cos >= 0.88)
        if is_match:
            strength = max(lex, (cos or 0.0))
            if strength > best_score:
                best_score = strength
                best = data
    return best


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
