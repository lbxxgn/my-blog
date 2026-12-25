"""伴侣 Agentic 长期记忆、混合召回、审计日志与气泡反馈。 - recall"""

import json
import math
from ..db import get_db_context

from .common import (
    AGENT_MEMORY_CATEGORIES,
    _PUBLIC_COLUMNS,
    _age_days,
    _bigrams,
    _cosine,
    _lexical_overlap,
    _log_change,
    _row_to_dict,
    _unpack_vector,
)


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
