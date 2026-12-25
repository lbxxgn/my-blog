"""伴侣 Agentic 长期记忆、混合召回、审计日志与气泡反馈。 - style"""

from ..db import get_db_context

from .common import (
    _PUBLIC_COLUMNS,
    _bigrams,
    _lexical_overlap,
    _row_to_dict,
)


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
