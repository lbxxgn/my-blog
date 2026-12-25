"""伴侣长期记忆：工具调用、向量检索、显式记忆指令、反思整理与回复反馈。 - retrieval"""

import logging
import sqlite3
from backend.models import (
    get_memory_state,
    list_style_rules,
    list_agent_memories,
    recall_agent_memories,
    touch_agent_memories_used,
)

logger = logging.getLogger(__name__)


def _embed_memory_text(user_id, text):
    """尝试调用已配置的 Embedding 服务；未启用或失败时返回 (None, '')，不影响主链路。"""
    try:
        from backend.ai_services.embeddings import embed_text, get_embedding_config
        config = get_embedding_config(user_id)
        if not config or not config.get('enabled') or not config.get('api_key'):
            return None, ''
        vector = embed_text((text or '')[:1500], config)
        model = config.get('model') or ''
        return vector, model
    except Exception as exc:
        logger.info('伴侣记忆向量生成跳过: %s', exc)
        return None, ''


def _embed_with_model_name(user_id, text, model_name=''):
    vector, model = _embed_memory_text(user_id, text)
    return vector, (model_name or model)


def recall_relevant_memories(user_id, query, limit=10, categories=None, exclude_ids=None, include_history=False):
    """词法 + 可选向量 + 重要度 + 行为计数的混合召回（支持查历史时序版本）。"""
    query_vector, _ = _embed_memory_text(user_id, query) if query else (None, '')
    try:
        rows = recall_agent_memories(
            user_id, query, limit=limit, query_vector=query_vector,
            categories=categories, min_score=0.14,
            include_history=include_history,
        )
        if exclude_ids:
            ex = set(exclude_ids)
            rows = [r for r in rows if r['id'] not in ex]
        return rows
    except sqlite3.OperationalError:
        return []


def build_agent_memory_context(user_id, message, prior_user_context='', exclude_ids=None):
    """组装跨会话记忆注入块：Core 整体印象 + 三层分池召回 + 1-hop 关联 + 条件化说话经验。

    分池预算避免事实/近况互相挤占（ENGRAM 分层经验），并控制总条数防规则过载。
    """
    from backend.models.companion_memory import _PUBLIC_COLUMNS, get_db_context, _row_to_dict

    exclude_set = set(exclude_ids or [])
    query = f'{prior_user_context}\n{message}'.strip() or message
    try:
        core_profile = (get_memory_state(user_id, 'core_profile', '') or '').strip()[:600]
    except Exception:
        core_profile = ''

    try:
        pinned_rows = [
            m for m in list_agent_memories(user_id, status='active', limit=200)
            if m.get('pinned') and m['id'] not in exclude_set and m['category'] != 'style'
        ][:4]
        sem_rows = recall_relevant_memories(
            user_id, query, limit=5,
            categories=['fact', 'preference', 'relationship'], exclude_ids=exclude_set,
        )
        ev_rows = recall_relevant_memories(
            user_id, query, limit=3,
            categories=['event'], exclude_ids=exclude_set,
        )
    except Exception as exc:
        logger.info('伴侣记忆上下文读取跳过: %s', exc)
        pinned_rows, sem_rows, ev_rows = [], [], []

    seen = set(exclude_set)
    merged = []
    for group in (pinned_rows, sem_rows, ev_rows):
        for item in group:
            if item['id'] not in seen and len(merged) < 12:
                seen.add(item['id'])
                merged.append(item)

    # 1-hop 关联扩展：带出已命中记忆直接关联的 1～2 条记忆
    linked_candidates = {}
    for item in list(merged)[:8]:
        for rid in item.get('related_ids') or []:
            if rid not in seen and rid not in linked_candidates:
                linked_candidates[rid] = True
    if linked_candidates:
        try:
            placeholders = ','.join('?' for _ in linked_candidates)
            with get_db_context() as conn:
                rows = conn.execute(
                    f'SELECT {_PUBLIC_COLUMNS} FROM companion_agent_memories '
                    f"WHERE user_id = ? AND status = 'active' AND category != 'style' "
                    f'AND id IN ({placeholders})',
                    [user_id, *linked_candidates.keys()],
                ).fetchall()
            extras = sorted(
                (_row_to_dict(r) for r in rows),
                key=lambda m: (-int(m.get('salience') or 5), m['id']),
            )[:2]
            for item in extras:
                if len(merged) < 14 and item['id'] not in seen:
                    seen.add(item['id'])
                    merged.append(item)
        except sqlite3.OperationalError as exc:
            logger.info('伴侣记忆 1-hop 关联扩展跳过: %s', exc)

    # 程序层：带触发条件的 ACE 说话经验（召回时把用户本轮话放进条件匹配）
    style_rules = list_style_rules(user_id, query=message or query, limit=3)
    style_rules = [r for r in style_rules if r['id'] not in exclude_set][:3]
    style_lines = []
    for r in style_rules:
        text = r['content']
        if r.get('condition') and r['condition'] not in text:
            text = f"{r['condition']}：{text}"
        style_lines.append(text)

    implicit_lines = []
    try:
        from backend.models import list_companion_assertions
        for a in list_companion_assertions(user_id, status='confirmed', limit=20):
            text = (a.get('assertion_text') or '').strip()
            if text and len(implicit_lines) < 2 and not any(text[:10] in ln for ln in style_lines):
                implicit_lines.append(text[:120])
    except Exception:
        pass

    lines = []
    if core_profile:
        lines.append(
            '你心底对这个人的整体印象（是你自己的感觉底色，别当成条目念出来）：\n'
            f'<core_profile>\n{core_profile}\n</core_profile>'
        )

    if merged:
        mem_lines = []
        for m in merged:
            date_hint = str(m.get('created_at') or '')[:10]
            if m['category'] == 'event' and date_hint:
                mem_lines.append(f'- {m["content"]}（{date_hint}记）')
            else:
                mem_lines.append(f'- {m["content"]}')
        lines.append(
            '你记得关于这个人的一些事（不用硬凑进回复；最新的原话永远优先于旧记忆，也别在聊天里说出“记忆库/档案”这种词）：\n'
            + '\n'.join(mem_lines)
        )

    if style_lines:
        lines.append(
            '相处里慢慢摸索出的说话分寸（当前话题对得上就参考，对不上别硬套）：\n'
            + '\n'.join(f'- {ln}' for ln in style_lines)
        )

    if implicit_lines:
        lines.append(
            '你平时从 TA 那里留意到的小习惯（是你自己的观察，不是 TA 下的指令）：\n'
            + '\n'.join(f'- {ln}' for ln in implicit_lines)
        )

    non_pinned_ids = [m['id'] for m in merged if not m.get('pinned')]
    if non_pinned_ids:
        try:
            touch_agent_memories_used(user_id, non_pinned_ids)
        except Exception:
            pass

    examples = list_agent_memories(user_id, status='active', category='style', limit=40)
    examples = [m for m in examples if m.get('example_reply') and m['id'] not in exclude_set][:2]
    style_examples = [
        {
            'id': m['id'], 'content': m['content'],
            'user': m.get('example_user') or '', 'assistant': m['example_reply'],
            'example_user': m.get('example_user') or '', 'example_reply': m['example_reply'],
        }
        for m in examples
    ]
    if style_examples:
        ex_block = '\n'.join(
            f"对方说：{e['user'][:80]}\n你当时这样回得挺好：{e['assistant'][:200]}"
            for e in style_examples if e['user']
        )
        if ex_block:
            lines.append('这两次回复的感觉对方挺受用，可以学那个劲儿（别照抄内容）：\n' + ex_block)

    return {
        'text': ('<agent_memories>\n' + '\n\n'.join(lines) + '\n</agent_memories>') if lines else '',
        'style_examples': style_examples,
        'memory_ids': [m['id'] for m in merged],
        'style_ids': [r['id'] for r in style_rules],
        'core_profile': core_profile,
    }
