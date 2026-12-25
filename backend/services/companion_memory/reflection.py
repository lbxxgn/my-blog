"""伴侣长期记忆：工具调用、向量检索、显式记忆指令、反思整理与回复反馈。 - reflection"""

import logging
import sqlite3
from backend.models import (
    supersede_agent_memory,
    add_agent_memory_note,
    archive_agent_memory,
    get_agent_memory,
    is_user_forgotten,
    update_agent_memory,
)
from backend.models.companion_memory import get_db_context
from backend.ai_services.companion_memory import (
    reflect_chat_memory,
)

from .retrieval import (
    _embed_memory_text,
    recall_relevant_memories,
)
from .tools import (
    _safe_list_active,
    handle_explicit_memory_command_is_pure_command,
    save_memory_with_vector,
    save_style_lesson,
)

logger = logging.getLogger(__name__)


_REFLECTION_OP_LIMIT = 3


def process_memory_reflection(user_id, user_message, assistant_reply, conversation_id=None,
                              recent_messages=None, provider=None):
    user_message = (user_message or '').strip()
    assistant_reply = (assistant_reply or '').strip()
    if len(user_message) < 4:
        return {'skipped': True, 'added': 0, 'updated': 0, 'archived': 0, 'ops': []}
    if handle_explicit_memory_command_is_pure_command(user_message):
        return {'skipped': True, 'explicit': True, 'added': 0, 'updated': 0, 'archived': 0, 'ops': []}

    related = recall_relevant_memories(user_id, user_message, limit=10)
    active_recent = _safe_list_active(user_id, limit=16)
    pinned = [m for m in _safe_list_active(user_id, limit=200) if m.get('pinned')][:4]
    seen = set()
    candidates = []
    for m in related + pinned + active_recent:
        if m['id'] not in seen:
            seen.add(m['id'])
            candidates.append(m)
        if len(candidates) >= 20:
            break

    recent_lines = ''
    for item in (recent_messages or [])[-6:]:
        role = '用户' if item.get('role') == 'user' else '伴侣'
        recent_lines += f"{role}：{str(item.get('content') or '')[:300]}\n"

    result = None
    reflection = None
    usage = {'tokens_used': 0, 'input_tokens': 0, 'output_tokens': 0}
    try:
        reflection, result = reflect_chat_memory(
            user_id, user_message, assistant_reply, recent_context=recent_lines,
            candidate_memories=candidates, provider=provider,
        )
        usage = {
            'tokens_used': result.get('tokens_used', 0),
            'input_tokens': result.get('input_tokens', 0),
            'output_tokens': result.get('output_tokens', 0),
            'model': result.get('model'),
            'cost': result.get('cost'),
            'currency': result.get('currency', 'CNY'),
        }
    except Exception as exc:
        logger.info('伴侣后台记忆反思跳过: user=%s err=%s', user_id, exc)
        return {'skipped': True, 'error': str(exc)[:120], 'added': 0, 'updated': 0, 'archived': 0, 'ops': []}

    applied, added, updated, archived = [], 0, 0, 0
    protected_skipped = 0
    for op in reflection.get('ops', [])[:_REFLECTION_OP_LIMIT]:
        kind = op['op']
        try:
            if kind == 'add':
                mem_id, created = save_memory_with_vector(
                    user_id, category=op['category'], content=op['content'],
                    salience=op['salience'], source='reflection',
                    conversation_id=conversation_id, evidence_quote=user_message[:120],
                    actor='reflector', reason=op['reason'] or '后台反思自动记录',
                    respect_tombstone=True,
                )
                if mem_id and created:
                    added += 1
                    applied.append({'op': 'add', 'id': mem_id, 'content': op['content']})
            elif kind == 'update':
                mid = op['memory_id']
                existing = get_agent_memory(user_id, mid)
                if not existing or existing['status'] != 'active':
                    continue
                # 信任护栏：用户亲记（manual）和置顶记忆内容不可被反思器覆盖
                if existing.get('source') == 'manual' or existing.get('pinned'):
                    protected_skipped += 1
                    continue
                if is_user_forgotten(user_id, op['content']):
                    continue
                vector, model = _embed_memory_text(user_id, op['content'])
                if op['category'] == 'style':
                    mid_new, _ = save_style_lesson(
                        user_id, op['content'], salience=op['salience'],
                        source='reflection', actor='reflector', reason=op['reason'] or '反思器更新经验',
                    )
                    updated += 1
                    applied.append({'op': 'update', 'id': mid_new or mid, 'content': op['content']})
                elif op['category'] in ('fact', 'preference', 'relationship'):
                    # 事实/偏好状态变更走时序替代：保留旧版本可查历史
                    new_id, ok = supersede_agent_memory(
                        user_id, mid, op['content'], category=op['category'],
                        salience=op['salience'], source='reflection', actor='reflector',
                        reason=op['reason'] or '反思器时序更新', evidence_quote=user_message[:120],
                        embedding=vector, embedding_model=model,
                    )
                    if ok and new_id:
                        updated += 1
                        applied.append({'op': 'supersede', 'id': new_id, 'old_id': mid, 'content': op['content']})
                else:
                    updated_row = update_agent_memory(
                        user_id, mid, content=op['content'], category=op['category'],
                        salience=op['salience'], actor='reflector',
                        reason=op['reason'] or '后台反思修正记忆',
                        embedding=vector, embedding_model=model,
                    )
                    if updated_row:
                        updated += 1
                        applied.append({'op': 'update', 'id': mid, 'content': updated_row['content']})
            elif kind == 'archive':
                mid = op['memory_id']
                existing = get_agent_memory(user_id, mid)
                if not existing or existing['status'] != 'active':
                    continue
                # 用户亲记与置顶记忆都只有用户本人能删，反思器无权归档
                if existing.get('pinned') or existing.get('source') == 'manual':
                    protected_skipped += 1
                    continue
                if archive_agent_memory(user_id, mid, reason=op['reason'] or '背景反思认为已过时', actor='reflector'):
                    archived += 1
                    applied.append({'op': 'archive', 'id': mid, 'content': existing['content']})
        except Exception as exc:
            logger.info('反思器单条操作跳过: %s', exc)
            continue

    inner_note = (reflection.get('inner_note') or '').strip()
    if inner_note:
        try:
            add_agent_memory_note(user_id, inner_note, actor='reflector')
        except sqlite3.OperationalError:
            pass

    if usage.get('tokens_used'):
        try:
            from backend.services.companion_understanding import _record_deep_usage
            _record_deep_usage(user_id, 'companion_memory_reflect', usage)
        except Exception:
            pass

    return {
        'skipped': False, 'added': added, 'updated': updated,
        'archived': archived, 'ops': applied, 'inner_note': inner_note,
        'protected_skipped': protected_skipped,
    }


def run_memory_reflection_task(user_id, user_message, assistant_reply, conversation_id=None):
    """后台任务队列入口：直接按 ID 重读最近对话做反思。"""
    recent = []
    try:
        with get_db_context() as conn:
            rows = conn.execute(
                '''
                SELECT role, content FROM companion_messages
                WHERE conversation_id = ? ORDER BY id DESC LIMIT 6
                ''',
                (conversation_id,),
            ).fetchall()
        recent = [{'role': r['role'], 'content': r['content']} for r in reversed(rows)]
    except sqlite3.OperationalError:
        pass
    result = process_memory_reflection(
        user_id, user_message, assistant_reply, conversation_id=conversation_id,
        recent_messages=recent,
    )
    try:
        from backend.services.companion_dream import maybe_schedule_memory_dream
        maybe_schedule_memory_dream(user_id)
    except Exception:
        pass
    return result


def schedule_memory_reflection(user_id, conversation_id, user_message, assistant_reply, message_id=None):
    """把反思任务异步塞进后台队列（聊天接口立即返回，零延迟增加）。"""
    if len((user_message or '').strip()) < 6:
        return None
    if handle_explicit_memory_command_is_pure_command((user_message or '').strip()):
        return None
    try:
        from backend.services.task_queue import enqueue
        dedupe = f"companion-mem-reflect:{user_id}:{message_id}" if message_id else None
        return enqueue(
            'companion_memory_reflect',
            {
                'user_id': user_id, 'conversation_id': conversation_id,
                'user_message': user_message, 'assistant_reply': assistant_reply,
            },
            dedupe_key=dedupe,
            delay_seconds=8,
        )
    except Exception as exc:
        logger.info('伴侣记忆反思任务入队跳过: %s', exc)
        return None
