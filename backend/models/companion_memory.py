"""伴侣自进化 Agentic 记忆：结构化长期记忆、混合召回、变更审计快照、时序替代与回滚。

与早期基于文章观察的 ``companion_memories`` / ``companion_user_assertions`` 并存：
- 本模块存储聊天中形成的事实、近况事件、关系共同记忆、相处经验（style）以及用户主动记/忘的内容；
- 跨会话共享（不按单个 conversation_id 隔离），通过词法 + 向量（可选）+ 重要度/效用混合排序召回；
- 用户主动忘掉的内容写入 ``forget`` 日志作为“墓碑”，后台自动反思/整理不得再把它加回来；
- 状态被新事实取代时走非破坏性时序替代（``status='superseded'`` + ``superseded_by``），保留历史可追溯；
- 所有修改/归档/合并/批次整理都在日志里记录完整 ``before`` 快照（``snapshot_json``），支持单条或整批一键撤销。
"""

import json
import math
from array import array
from datetime import datetime, timezone

from .db import get_db_context

__all__ = [
    'AGENT_MEMORY_CATEGORIES',
    'AGENT_MEMORY_CATEGORY_LABELS',
    'add_agent_memory',
    'update_agent_memory',
    'archive_agent_memory',
    'supersede_agent_memory',
    'merge_agent_memory_evidence',
    'find_near_duplicate_memory',
    'adjust_style_counters',
    'list_style_rules',
    'add_related_links',
    'rollback_agent_memory_log',
    'rollback_memory_batch',
    'get_memory_state',
    'set_memory_state',
    'add_memory_audit_entry',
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
AGENT_MEMORY_SOURCES = {'chat_auto', 'agent_tool', 'feedback', 'manual', 'reflection', 'chat_explicit', 'dream'}

_PUBLIC_COLUMNS = (
    'id, user_id, category, content, keywords, salience, pinned, status, superseded_by, '
    'source, conversation_id, evidence_quote, example_user, example_reply, condition, '
    'helpful, harmful, related_ids, '
    'embedding_model, hit_count, last_used_at, last_confirmed_at, created_at, updated_at'
)


def _now_sql():
    return datetime.now(timezone.utc).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S')


def _age_days(value):
    if not value:
        return 0.0
    try:
        text = str(value).replace('T', ' ')[:19]
        dt = datetime.strptime(text, '%Y-%m-%d %H:%M:%S')
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        return max(0.0, (now - dt).total_seconds() / 86400.0)
    except (TypeError, ValueError):
        return 0.0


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


def _parse_related(value):
    if isinstance(value, list):
        raw = value
    else:
        try:
            raw = json.loads(value or '[]')
        except (TypeError, ValueError):
            raw = []
    out = []
    if isinstance(raw, list):
        for item in raw:
            try:
                val = int(item)
            except (TypeError, ValueError):
                continue
            if val > 0 and val not in out:
                out.append(val)
    return out[:12]


def _row_to_dict(row, include_vector=False):
    if row is None:
        return None
    keys = row.keys() if hasattr(row, 'keys') else []
    data = {k: row[k] for k in keys if k not in ('embedding', 'snapshot_json')}
    if 'pinned' in data:
        data['pinned'] = bool(data['pinned'])
    if 'related_ids' in data:
        data['related_ids'] = _parse_related(data['related_ids'])
    data.setdefault('helpful', 0)
    data.setdefault('harmful', 0)
    data.setdefault('condition', '')
    data.setdefault('category_label', AGENT_MEMORY_CATEGORY_LABELS.get(data.get('category'), data.get('category', '')))
    if include_vector and 'embedding' in keys:
        data['_vector'] = _unpack_vector(row['embedding'])
    return data


def _fetch_full(conn, user_id, memory_id):
    row = conn.execute(
        f'SELECT {_PUBLIC_COLUMNS} FROM companion_agent_memories WHERE id = ? AND user_id = ?',
        (memory_id, user_id),
    ).fetchone()
    return _row_to_dict(row)


def _log_change(conn, user_id, memory_id, action, actor, content, reason,
                before=None, after=None, extra_snapshot=None, batch_id=''):
    snap = dict(extra_snapshot or {})
    if before is not None:
        snap['before'] = before
    if after is not None:
        snap['after'] = after
    snapshot_json = json.dumps(snap, ensure_ascii=False) if snap else ''
    cursor = conn.execute(
        '''
        INSERT INTO companion_agent_memory_logs
            (user_id, memory_id, action, actor, content, reason, snapshot_json, batch_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''',
        (
            user_id, memory_id, action, actor, _clean(content, 300), _clean(reason, 240),
            snapshot_json, str(batch_id or '')[:64],
        ),
    )
    return cursor.lastrowid


def _set_state_conn(conn, user_id, key, value):
    conn.execute(
        '''
        INSERT INTO companion_memory_state (user_id, key, value, updated_at)
        VALUES (?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP
        ''',
        (user_id, str(key)[:60], str(value or '')),
    )


def add_memory_audit_entry(user_id, action, content, reason='', actor='dream',
                           memory_id=None, extra_snapshot=None, batch_id=''):
    """写入一条带结构化快照的审计/批次摘要日志，供后台审计与一键回滚。"""
    with get_db_context() as conn:
        return _log_change(
            conn, user_id, memory_id, action, actor, content, reason,
            extra_snapshot=extra_snapshot, batch_id=batch_id,
        )


def get_memory_state(user_id, key, default=''):
    try:
        with get_db_context() as conn:
            row = conn.execute(
                'SELECT value FROM companion_memory_state WHERE user_id = ? AND key = ?',
                (user_id, str(key)[:60]),
            ).fetchone()
    except Exception:
        return default
    return row['value'] if row else default


def set_memory_state(user_id, key, value):
    with get_db_context() as conn:
        _set_state_conn(conn, user_id, key, value)
    return True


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


def adjust_style_counters(user_id, memory_ids, helpful_delta=0, harmful_delta=0):
    """增减 style playbook 的 helpful / harmful 计数（下限为 0），返回实际更新条数。"""
    ids = []
    for item in memory_ids or []:
        try:
            val = int(item)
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
            SET helpful = MAX(0, helpful + ?), harmful = MAX(0, harmful + ?), updated_at = CURRENT_TIMESTAMP
            WHERE user_id = ? AND category = 'style' AND id IN ({placeholders})
            ''',
            (int(helpful_delta), int(harmful_delta), user_id, *ids),
        )
        return cursor.rowcount or 0


def list_style_rules(user_id, query='', limit=3):
    """按触发条件匹配度 + 有用性计数召回相处经验（不再盲推最近修改的 N 条）。"""
    limit = min(max(int(limit or 3), 1), 6)
    query_terms = _bigrams(query or '')
    with get_db_context() as conn:
        rows = conn.execute(
            f'''
            SELECT {_PUBLIC_COLUMNS} FROM companion_agent_memories
            WHERE user_id = ? AND status = 'active' AND category = 'style' AND example_reply = ''
            ORDER BY pinned DESC, updated_at DESC LIMIT 200
            ''',
            (user_id,),
        ).fetchall()
    scored = []
    for row in rows:
        data = _row_to_dict(row)
        helpful, harmful = data['helpful'] or 0, data['harmful'] or 0
        if not data['pinned'] and harmful >= 2 * helpful + 3:
            continue
        net = helpful - 1.5 * harmful
        cond_text = data.get('condition') or ''
        content = data['content']
        lex = _lexical_overlap(query_terms, content + ' ' + cond_text) if query_terms else 0.0
        cond_lex = _lexical_overlap(query_terms, cond_text) if (query_terms and cond_text) else 0.0
        relevance = max(lex, 1.25 * cond_lex)
        net_bonus = max(-0.15, min(0.25, 0.03 * net))
        score = 0.7 * relevance + net_bonus + 0.05 * ((data['salience'] or 5) / 10.0)
        if data['pinned']:
            score += 0.35
        # 无触发条件的通用经验给少量保底权重，保证好规则不会被完全埋没
        if not cond_text and relevance < 0.1:
            score += 0.09
        data['style_score'] = round(score, 4)
        scored.append(data)
    scored.sort(key=lambda it: (it['style_score'], it['helpful'] - it['harmful'], it['updated_at'] or ''), reverse=True)
    return scored[:limit]


def add_related_links(user_id, pairs, max_links=8, batch_id='', actor='dream', reason=''):
    """批量建立双向关联链接（自动去重、上限保护），并把受影响行的 before 快照写进同一条日志便于整批回滚。"""
    clean_pairs = []
    for pair in pairs or []:
        try:
            a, b = int(pair[0]), int(pair[1])
        except (TypeError, ValueError, IndexError):
            continue
        if a > 0 and b > 0 and a != b:
            clean_pairs.append((a, b))
    if not clean_pairs:
        return 0
    with get_db_context() as conn:
        affected = sorted({i for pair in clean_pairs for i in pair})
        placeholders = ', '.join('?' for _ in affected)
        rows = conn.execute(
            f'SELECT {_PUBLIC_COLUMNS} FROM companion_agent_memories '
            f'WHERE user_id = ? AND status = ? AND id IN ({placeholders})',
            [user_id, 'active', *affected],
        ).fetchall()
        current = {row['id']: _row_to_dict(row) for row in rows}
        valid_ids = set(current.keys())
        before_map = {str(i): current[i] for i in valid_ids}
        adj = {i: list(current[i].get('related_ids') or []) for i in valid_ids}
        for a, b in clean_pairs:
            if a not in valid_ids or b not in valid_ids:
                continue
            if b not in adj[a]:
                adj[a].append(b)
            if a not in adj[b]:
                adj[b].append(a)
        changed = 0
        for mid, links in adj.items():
            trimmed = links[-max_links:]
            if trimmed != (current[mid].get('related_ids') or []):
                conn.execute(
                    'UPDATE companion_agent_memories SET related_ids = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?',
                    (json.dumps(trimmed, ensure_ascii=False), mid, user_id),
                )
                changed += 1
        if changed:
            _log_change(conn, user_id, None, 'link', actor, f'建立 {changed} 条记忆关联',
                        reason or '关联相关记忆以便多跳联想', extra_snapshot={'before_map': before_map}, batch_id=batch_id)
    return changed


def recall_agent_memories(user_id, query, limit=8, query_vector=None, categories=None,
                          min_score=0.14, include_history=False):
    """词法 + 向量（可选）+ 重要度/置顶/使用强化/温和时间因子的混合召回。"""
    limit = min(max(int(limit or 8), 1), 30)
    statuses = ('active', 'superseded') if include_history else ('active',)
    placeholders = ', '.join('?' for _ in statuses)
    conditions = [f'status IN ({placeholders})', 'user_id = ?']
    params = [*statuses, user_id]
    if categories:
        cats = [c for c in categories if c in AGENT_MEMORY_CATEGORIES]
        if not cats:
            return []
        cat_ph = ', '.join('?' for _ in cats)
        conditions.append(f'category IN ({cat_ph})')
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
        is_history = data['status'] != 'active'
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
        # 命中使用强化（对数封顶，防止富者愈富失控）
        hit_count = data.get('hit_count') or 0
        usage_bonus = min(0.16, 0.04 * math.log1p(max(0, hit_count)))
        # 只对非置顶的短期 event 做温和排序时间因子（半衰期 30 天，最低 0.65 倍，绝不影响库内状态）
        time_factor = 1.0
        if data['category'] == 'event' and not pinned and not is_history:
            days = _age_days(data.get('last_confirmed_at') or data.get('updated_at') or data.get('created_at'))
            decay = 0.5 ** (days / 30.0)
            time_factor = 0.65 + 0.35 * decay
        score = score * time_factor + usage_bonus
        if is_history:
            score *= 0.82
            data['is_history'] = True
        else:
            data['is_history'] = False
        data['score'] = round(score, 4)
        if is_history:
            # 历史版本只在有相关词命中时返回，且不要求满足当前记忆的 relevance 强阈值
            if lex >= 0.18 or (cos is not None and cos >= 0.4):
                scored.append(data)
        elif pinned:
            scored.append(data)
        elif (relevant or cos is not None) and score >= min_score:
            scored.append(data)
    # 上面元组排序统一按：当前记忆优先（is_history=False 在前），其余分数高者在前
    scored.sort(
        key=lambda item: (1 if item['is_history'] else 0, -item['score'], -int(item['pinned'])),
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


def _public_log_row(row):
    data = {
        'id': row['id'], 'memory_id': row['memory_id'], 'action': row['action'],
        'actor': row['actor'], 'content': row['content'], 'reason': row['reason'],
        'created_at': row['created_at'], 'category': row['category'],
        'memory_status': row['memory_status'], 'batch_id': row['batch_id'] or '',
    }
    try:
        snap = json.loads(row['snapshot_json'] or '{}')
    except (TypeError, ValueError):
        snap = {}
    data['has_snapshot'] = bool(snap)
    return data


def list_agent_memory_logs(user_id, limit=40):
    limit = min(max(int(limit or 40), 1), 200)
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT l.id, l.memory_id, l.action, l.actor, l.content, l.reason, l.created_at,
                   l.snapshot_json, l.batch_id,
                   m.category, m.status AS memory_status
            FROM companion_agent_memory_logs l
            LEFT JOIN companion_agent_memories m ON m.id = l.memory_id
            WHERE l.user_id = ?
            ORDER BY l.id DESC LIMIT ?
            ''',
            (user_id, limit),
        ).fetchall()
    return [_public_log_row(row) for row in rows]


def _restore_row_fields(conn, user_id, before):
    """按 before 快照恢复一行记忆的可变与状态字段。"""
    if not before or not before.get('id'):
        return
    conn.execute(
        '''
        UPDATE companion_agent_memories
        SET content = ?, category = ?, salience = ?, pinned = ?, status = ?,
            superseded_by = ?, condition = ?, helpful = ?, harmful = ?,
            related_ids = ?, evidence_quote = ?, example_user = ?, example_reply = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND user_id = ?
        ''',
        (
            before['content'], before['category'], before.get('salience', 5),
            int(bool(before.get('pinned'))), before.get('status', 'active'),
            before.get('superseded_by'), before.get('condition') or '',
            before.get('helpful') or 0, before.get('harmful') or 0,
            json.dumps(_parse_related(before.get('related_ids')), ensure_ascii=False),
            before.get('evidence_quote') or '',
            before.get('example_user') or '', before.get('example_reply') or '',
            before['id'], user_id,
        ),
    )


def _apply_snapshot_to_conn(conn, user_id, snap):
    """在给定事务内应用单个快照回滚（恢复 before / before_map，软归档 created_ids，恢复 core_before）。"""
    if not isinstance(snap, dict):
        return False
    applied = False
    before_map = snap.get('before_map')
    if isinstance(before_map, dict):
        for row in before_map.values():
            if isinstance(row, dict) and row.get('id'):
                _restore_row_fields(conn, user_id, row)
                applied = True
    elif isinstance(snap.get('before'), dict) and snap['before'].get('id'):
        _restore_row_fields(conn, user_id, snap['before'])
        applied = True

    created_ids = snap.get('created_ids') or []
    if isinstance(created_ids, list) and created_ids:
        clean_ids = []
        for i in created_ids:
            try:
                val = int(i)
            except (TypeError, ValueError):
                continue
            if val > 0:
                clean_ids.append(val)
        if clean_ids:
            ph = ', '.join('?' for _ in clean_ids)
            conn.execute(
                f"UPDATE companion_agent_memories SET status = 'archived', pinned = 0, updated_at = CURRENT_TIMESTAMP "
                f'WHERE user_id = ? AND id IN ({ph})',
                [user_id, *clean_ids],
            )
            applied = True

    if 'core_before' in snap:
        _set_state_conn(conn, user_id, 'core_profile', snap.get('core_before') or '')
        applied = True
    return applied


def rollback_agent_memory_log(user_id, log_id):
    """撤销某一条审计日志对应的变更（dream_batch 摘要日志自动整批回滚）。返回是否成功。"""
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT id, memory_id, action, batch_id, snapshot_json, content FROM companion_agent_memory_logs '
            'WHERE id = ? AND user_id = ?',
            (log_id, user_id),
        ).fetchone()
        if not row or row['action'] == 'rollback':
            return False
        if row['action'] == 'dream_batch' and row['batch_id']:
            # 转交整批回滚（在同事务内做：先把 dream_batch 快照和其余同批次行日志合并处理）
            return _rollback_batch_in_conn(conn, user_id, row['batch_id'], row)
        try:
            snap = json.loads(row['snapshot_json'] or '{}')
        except (TypeError, ValueError):
            snap = {}
        if not snap or snap.get('reverted'):
            return False
        if not _apply_snapshot_to_conn(conn, user_id, snap):
            return False
        snap['reverted'] = True
        conn.execute('UPDATE companion_agent_memory_logs SET snapshot_json = ? WHERE id = ? AND user_id = ?',
                     (json.dumps(snap, ensure_ascii=False), log_id, user_id))
        _log_change(conn, user_id, row['memory_id'], 'rollback', 'user', row['content'],
                    f'撤销了第 {log_id} 次记忆变更')
    return True


def _rollback_batch_in_conn(conn, user_id, batch_id, summary_row=None):
    """按 before_map 精确恢复整批改动，或按同批次子日志的 before 逆序恢复。"""
    batch_rows = conn.execute(
        "SELECT id, memory_id, action, snapshot_json FROM companion_agent_memory_logs "
        "WHERE user_id = ? AND batch_id = ? AND action != 'rollback' ORDER BY id DESC",
        (user_id, batch_id),
    ).fetchall()
    if summary_row is None:
        for r in batch_rows:
            if r['action'] == 'dream_batch':
                summary_row = r
                break
    restored_any = False
    if summary_row and summary_row['snapshot_json']:
        try:
            snap = json.loads(summary_row['snapshot_json'])
        except (TypeError, ValueError):
            snap = {}
        if snap and not snap.get('reverted') and _apply_snapshot_to_conn(conn, user_id, snap):
            snap['reverted'] = True
            conn.execute(
                'UPDATE companion_agent_memory_logs SET snapshot_json = ? WHERE id = ? AND user_id = ?',
                (json.dumps(snap, ensure_ascii=False), summary_row['id'], user_id),
            )
            restored_any = True
    else:
        for r in batch_rows:
            try:
                snap = json.loads(r['snapshot_json'] or '{}')
            except (TypeError, ValueError):
                snap = {}
            if snap and _apply_snapshot_to_conn(conn, user_id, snap):
                restored_any = True
    if not restored_any:
        return False
    _log_change(conn, user_id, None, 'rollback', 'user', f'回滚整理批次 {batch_id}',
                '撤销了这一批记忆自动整理的全部改动')
    return True


def rollback_memory_batch(user_id, batch_id):
    batch_id = str(batch_id or '').strip()[:64]
    if not batch_id:
        return False
    with get_db_context() as conn:
        return _rollback_batch_in_conn(conn, user_id, batch_id)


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
