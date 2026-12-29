"""伴侣记忆的 Dreaming 大整理：低频空闲整理、Core 常驻画像晋升、快照批次与自动调度。

设计借鉴 Letta sleep-time compute 与 Anthropic dreaming：
- 前台主对话只读记忆，不在聊天中承担重整理负担；
- 后台 Dreaming 在没有延迟压力的环境里做跨会话合并、关联与 Core 画像晋升；
- 顶层常驻 Core 画像严格限制在 600 字以内（防注入膨胀导致“像守规则的客服”）；
- 每次整理打完整 before_map 快照与 batch_id，用户可在后台一键整批回滚。
"""

import logging
import sqlite3
import threading
import uuid
from datetime import datetime, timezone

from backend.models import (
    add_memory_audit_entry,
    add_related_links,
    archive_agent_memory,
    get_companion_settings,
    get_memory_state,
    is_user_forgotten,
    list_agent_memories,
    list_style_rules,
    set_memory_state,
    supersede_agent_memory,
    update_agent_memory,
)

logger = logging.getLogger(__name__)

_DREAM_LOCKS = {}
_DREAM_LOCKS_GUARD = threading.Lock()

CORE_PROFILE_KEY = 'core_profile'
LAST_DREAM_AT_KEY = 'last_dream_at'
DREAM_CHANGE_THRESHOLD = 8
DREAM_MIN_ACTIVE_MEMORIES = 8
DREAM_COOLDOWN_HOURS = 8


def get_core_profile(user_id):
    """读取 Dreaming 维护的 Core 常驻画像（≤600 字），失败或未配置时返回空串。"""
    try:
        text = (get_memory_state(user_id, CORE_PROFILE_KEY, '') or '').strip()
    except Exception:
        text = ''
    return text[:600]


def _lock_for(user_id):
    with _DREAM_LOCKS_GUARD:
        lock = _DREAM_LOCKS.get(user_id)
        if lock is None:
            lock = threading.Lock()
            _DREAM_LOCKS[user_id] = lock
        return lock


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _parse_sql_ts(value):
    if not value:
        return None
    try:
        return datetime.strptime(str(value).replace('T', ' ')[:19], '%Y-%m-%d %H:%M:%S')
    except (TypeError, ValueError):
        return None


def _recent_dream_change_count(user_id, since_str=''):
    try:
        from backend.models.companion_memory import get_db_context
        with get_db_context() as conn:
            if since_str:
                row = conn.execute(
                    "SELECT COUNT(*) AS c FROM companion_agent_memory_logs "
                    "WHERE user_id = ? AND action IN ('add', 'update', 'supersede', 'reinforce') "
                    'AND created_at > ?',
                    (user_id, since_str),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) AS c FROM companion_agent_memory_logs "
                    "WHERE user_id = ? AND action IN ('add', 'update', 'supersede', 'reinforce')",
                    (user_id,),
                ).fetchone()
        return int(row['c'] if row else 0)
    except sqlite3.OperationalError:
        return 0


def maybe_schedule_memory_dream(user_id):
    """在每次后台反思结束后检查是否值得排一次 Dreaming 大整理（冷却 + 变动阈值 + 队列去重）。"""
    try:
        settings = get_companion_settings(user_id)
        if not settings or not settings.get('enabled'):
            return None
        last_dream_at = (get_memory_state(user_id, LAST_DREAM_AT_KEY, '') or '').strip()
        last_dt = _parse_sql_ts(last_dream_at)
        if last_dt and (_utcnow() - last_dt).total_seconds() < DREAM_COOLDOWN_HOURS * 3600:
            return None
        active_non_style = list_agent_memories(
            user_id, status='active', category=['fact', 'event', 'preference', 'relationship'], limit=200,
        )
        if len(active_non_style) < DREAM_MIN_ACTIVE_MEMORIES:
            return None
        changes = _recent_dream_change_count(user_id, last_dream_at)
        if changes < DREAM_CHANGE_THRESHOLD:
            return None
        from backend.services.task_queue import enqueue
        return enqueue(
            'companion_memory_dream',
            {'user_id': user_id},
            dedupe_key=f'companion_memory_dream:{user_id}',
            delay_seconds=30,
            max_attempts=2,
            priority=3,
        )
    except Exception as exc:
        logger.info('伴侣 Dreaming 自动调度跳过: user=%s err=%s', user_id, exc)
        return None


def run_memory_dream(user_id, provider=None, force=False):
    """执行一次记忆大整理，返回摘要字典（任何单步失败都在护栏内安全降级）。"""
    from backend.services.companion.memory.feedback import _apply_chat_model_override
    from backend.services.companion.memory.feedback import _provider_for_user
    from backend.services.companion.memory.retrieval import _embed_memory_text
    from backend.services.companion.llm.memory import consolidate_memory_dream

    lock = _lock_for(user_id)
    if not lock.acquire(blocking=False):
        return {'skipped': True, 'reason': '上一次记忆整理还在进行中'}

    try:
        settings = get_companion_settings(user_id) or {}
        if not force and not settings.get('enabled'):
            return {'skipped': True, 'reason': '伴侣功能未开启'}

        non_style = list_agent_memories(
            user_id, status='active', category=['fact', 'event', 'preference', 'relationship'], limit=180,
        )
        last_dream_at = (get_memory_state(user_id, LAST_DREAM_AT_KEY, '') or '').strip()
        changes = _recent_dream_change_count(user_id, last_dream_at)
        if not force:
            if len(non_style) < DREAM_MIN_ACTIVE_MEMORIES or changes < DREAM_CHANGE_THRESHOLD:
                return {'skipped': True, 'reason': '记忆变动还不够多，无需大整理', 'changes': changes}
        elif not non_style:
            return {'skipped': True, 'reason': '目前还没有可整理的长期记忆'}

        try:
            prov = _apply_chat_model_override(
                _provider_for_user(user_id, provider), settings.get('chat_model'),
            )
        except Exception as exc:
            return {'skipped': True, 'error': str(exc)[:160]}

        core_before = get_core_profile(user_id)
        try:
            style_rules = list_style_rules(user_id, limit=8)
        except Exception:
            style_rules = []

        try:
            plan, llm_result = consolidate_memory_dream(
                user_id, non_style, current_core_profile=core_before,
                style_summary=[r['content'] for r in style_rules], provider=prov,
            )
        except Exception as exc:
            logger.info('伴侣 Dreaming 模型调用失败: user=%s err=%s', user_id, exc)
            return {'skipped': True, 'error': f'整理模型调用失败：{str(exc)[:120]}'}

        # 生成批次 ID，并完整快照当前所有活跃行（供整批一键回滚）
        batch_id = 'dream_' + _utcnow().strftime('%Y%m%d%H%M%S') + '_' + uuid.uuid4().hex[:6]
        active_all = list_agent_memories(user_id, status='active', limit=500)
        before_map = {str(m['id']): m for m in active_all}

        by_id = {m['id']: m for m in non_style}
        invalid_ids = set()  # 已归档或被替代的旧 ID（本批次后续操作不再碰）
        created_ids = []
        merged_groups = 0
        superseded_count = 0

        for m in plan.get('merges', []):
            keep_id = m['keep_id']
            keep = by_id.get(keep_id)
            if not keep or keep_id in invalid_ids:
                continue
            absorb_ok = []
            for aid in m['absorb_ids']:
                item = by_id.get(aid)
                if not item or aid in invalid_ids or aid == keep_id:
                    continue
                # 用户亲记/置顶记忆绝不被整理器当作冗余吸收掉
                if item.get('pinned') or item.get('source') == 'manual':
                    continue
                absorb_ok.append(aid)
            if not absorb_ok:
                continue

            # 若保留项本身不是用户亲记/置顶，才把新融合的内容写进去；否则保持用户原文不动
            keep_protected = bool(keep.get('pinned')) or keep.get('source') == 'manual'
            new_content = keep['content'] if keep_protected else m['content']
            if not keep_protected and new_content != keep['content']:
                vector, model_name = _embed_memory_text(user_id, new_content)
                update_agent_memory(
                    user_id, keep_id, content=new_content,
                    embedding=vector, embedding_model=model_name,
                    actor='dream', reason=m['reason'] or 'Dreaming 合并碎片事实',
                    batch_id=batch_id,
                )
            for aid in absorb_ok:
                if archive_agent_memory(
                    user_id, aid, reason=f"Dreaming 合并进 #{keep_id}（{m['reason'] or '内容相近'}）",
                    actor='dream', batch_id=batch_id,
                ):
                    invalid_ids.add(aid)
            # 顺带把被吸收条目的关联关系挂到保留条目上（保持连通）
            moved_links = []
            for aid in absorb_ok:
                for t_id in (by_id.get(aid) or {}).get('related_ids') or []:
                    if t_id not in invalid_ids and t_id != keep_id:
                        moved_links.append((keep_id, t_id))
            if moved_links:
                add_related_links(user_id, moved_links, batch_id=batch_id, actor='dream', reason='迁移被吸收条目的关联')
            merged_groups += 1

        merged_into_or_from = set(invalid_ids)
        for item in plan.get('supersedes', []):
            old_id = item['old_id']
            old = by_id.get(old_id)
            if not old or old_id in merged_into_or_from:
                continue
            if old.get('pinned') or old.get('source') == 'manual':
                continue
            if is_user_forgotten(user_id, item['content']):
                continue
            vector, model_name = _embed_memory_text(user_id, item['content'])
            new_id, ok = supersede_agent_memory(
                user_id, old_id, item['content'],
                category=old['category'], source='dream',
                actor='dream', reason=item['reason'] or 'Dreaming 时序状态替代',
                embedding=vector, embedding_model=model_name, batch_id=batch_id,
            )
            if ok and new_id:
                created_ids.append(new_id)
                merged_into_or_from.add(old_id)
                superseded_count += 1

        valid_pairs = [
            (a, b) for (a, b) in plan.get('links', [])
            if a not in merged_into_or_from and b not in merged_into_or_from
        ]
        link_count = add_related_links(
            user_id, valid_pairs, batch_id=batch_id, actor='dream', reason='Dreaming 关联相关记忆',
        ) if valid_pairs else 0

        core_after = (plan.get('core_profile') or '').strip()[:600]
        if core_after:
            set_memory_state(user_id, CORE_PROFILE_KEY, core_after)
        else:
            core_after = core_before
        now_str = _utcnow().strftime('%Y-%m-%d %H:%M:%S')
        set_memory_state(user_id, LAST_DREAM_AT_KEY, now_str)
        set_memory_state(user_id, 'last_dream_batch_id', batch_id)

        summary_text = (
            f'整理合并 {merged_groups} 组碎片，更新时序状态 {superseded_count} 条，'
            f'补充关联 {link_count} 处'
            + ('，并刷新了整体印象画像' if core_after and core_after != core_before else '')
        )
        add_memory_audit_entry(
            user_id, 'dream_batch', summary_text,
            reason='Dreaming 跨会话大整理（可一键撤销本批全部改动）',
            actor='dream', memory_id=None,
            extra_snapshot={
                'before_map': before_map,
                'created_ids': created_ids,
                'core_before': core_before,
            },
            batch_id=batch_id,
        )

        usage = llm_result or {}
        try:
            from backend.services.companion.understanding import _record_deep_usage
            _record_deep_usage(user_id, 'companion_memory_dream', {
                'tokens_used': usage.get('tokens_used', 0),
                'input_tokens': usage.get('input_tokens', 0),
                'output_tokens': usage.get('output_tokens', 0),
                'model': usage.get('model'),
                'cost': usage.get('cost'),
                'currency': usage.get('currency', 'CNY'),
            })
        except Exception:
            pass

        return {
            'skipped': False,
            'batch_id': batch_id,
            'merged': merged_groups,
            'superseded': superseded_count,
            'links': link_count,
            'core_profile': core_after,
            'summary': summary_text,
        }
    finally:
        lock.release()


def run_memory_dream_task(user_id):
    """后台任务队列入口。"""
    return run_memory_dream(user_id, force=False)
