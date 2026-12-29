"""伴侣长期记忆：工具调用、向量检索、显式记忆指令、反思整理与回复反馈。 - retrieval"""

import hashlib
import logging
import sqlite3
import threading
import time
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


_QUERY_EMB_CACHE = {}
_QUERY_EMB_LOCK = threading.Lock()
_QUERY_EMB_TTL = 60.0


def clear_query_embedding_cache():
    with _QUERY_EMB_LOCK:
        _QUERY_EMB_CACHE.clear()


def _cached_query_embedding(user_id, text):
    key_text = (text or '')[:1500]
    if not key_text.strip():
        return None, ''
    cache_key = (user_id, hashlib.sha256(key_text.encode('utf-8')).hexdigest())
    now = time.monotonic()
    with _QUERY_EMB_LOCK:
        hit = _QUERY_EMB_CACHE.get(cache_key)
        if hit and hit[2] > now:
            return hit[0], hit[1]
    vector, model = _embed_memory_text(user_id, key_text)
    if vector:
        with _QUERY_EMB_LOCK:
            if len(_QUERY_EMB_CACHE) >= 256:
                expired = [k for k, v in _QUERY_EMB_CACHE.items() if v[2] <= now]
                for k in expired:
                    _QUERY_EMB_CACHE.pop(k, None)
                if len(_QUERY_EMB_CACHE) >= 256:
                    _QUERY_EMB_CACHE.pop(next(iter(_QUERY_EMB_CACHE)))
            _QUERY_EMB_CACHE[cache_key] = (vector, model, now + _QUERY_EMB_TTL)
    return vector, model


def recall_relevant_memories(user_id, query, limit=10, categories=None, exclude_ids=None, include_history=False):
    """词法 + 可选向量 + 重要度 + 行为计数的混合召回（支持查历史时序版本）。"""
    query_vector, _ = _cached_query_embedding(user_id, query) if query else (None, '')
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
    except Exception as exc:
        logger.warning('伴侣 core_profile 读取失败: user=%s error=%s', user_id, exc)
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
        logger.warning('伴侣记忆上下文读取失败（本轮记忆注入将为空）: user=%s error=%s', user_id, exc)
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
    return {
        'text': ('<agent_memories>\n' + '\n\n'.join(lines) + '\n</agent_memories>') if lines else '',
        'style_examples': style_examples,
        'memory_ids': [m['id'] for m in merged],
        'style_ids': [r['id'] for r in style_rules],
        'core_profile': core_profile,
    }
