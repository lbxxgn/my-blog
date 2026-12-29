"""唯一画像快照与编辑器 AI 上下文（聊天、画像页、写作助手共用同一份事实源）。"""

import hashlib
import json
import logging

from backend.models import (
    get_companion_settings,
    get_memory_state,
    list_agent_memories,
    list_companion_user_assertions,
    list_companion_hypotheses,
    set_memory_state,
)

logger = logging.getLogger(__name__)

SNAPSHOT_KEY = 'profile_snapshot'
SNAPSHOT_SIG_KEY = 'profile_snapshot_sig'
MAX_SNAPSHOT_CHARS = 1300


def _collect_snapshot_material(user_id, settings):
    try:
        core_profile = (get_memory_state(user_id, 'core_profile', '') or '').strip()[:450]
    except Exception:
        core_profile = ''
    try:
        assertions = list_companion_user_assertions(user_id, active_only=True, limit=40)
    except Exception as exc:
        logger.info('快照断言读取跳过: %s', exc)
        assertions = []
    try:
        memories = list_agent_memories(user_id, status='active', limit=120)
    except Exception as exc:
        logger.info('快照记忆读取跳过: %s', exc)
        memories = []
    try:
        hyps = list_companion_hypotheses(user_id, statuses=['confirmed', 'supported'], limit=30)
    except Exception:
        hyps = []
    material = {
        'name': settings.get('preferred_name') or '',
        'about': settings.get('about_user') or '',
        'core': core_profile,
        'assertions': [
            (a.get('content') or '').strip()[:90]
            for a in assertions if (a.get('content') or '').strip()
        ][:10],
        'memories': [
            (m.get('content') or '').strip()[:85]
            for m in sorted(
                [m for m in memories if m.get('category') != 'style' and (m.get('content') or '').strip()],
                key=lambda m: (0 if m.get('pinned') else 1, -int(m.get('salience') or 5), m['id']),
            )
        ][:20],
        'hyps': [
            f"{(h.get('statement') or '').strip()[:70]}（条件：{(h.get('scope_condition') or '未限定')[:25]}）"
            for h in hyps if (h.get('statement') or '').strip()
        ][:6],
    }
    return material


def _assemble_snapshot(material):
    blocks = []
    # 称呼与 about_user 资料卡由统一的 about_user 提示块承载（含称呼行为指令），此处不重复拼
    if material['assertions']:
        blocks.append('对方明确纠正或确认过的事实（优先级最高）：\n' + '\n'.join(f"- {t}" for t in material['assertions']))
    if material['core']:
        blocks.append(f"整体印象底色：{material['core']}")
    if material['memories']:
        existing = '\n'.join(blocks)
        dedup_mems = [m for m in material['memories'] if m[:14] not in existing][:14]
        if dedup_mems:
            blocks.append('你记住的关于 TA 的事：\n' + '\n'.join(f"- {m}" for m in dedup_mems))
    if material['hyps'] and not material['core']:
        blocks.append('已被证据支持的条件化倾向（不是标签）：\n' + '\n'.join(f"- {h}" for h in material['hyps']))
    if not blocks and material['about']:
        blocks.append(f"本人自述资料卡：{material['about']}")

    text = '\n\n'.join(blocks).strip()
    return text[:MAX_SNAPSHOT_CHARS]


def get_profile_snapshot(user_id, settings=None, force=False):
    """获取唯一画像快照；基于材料哈希缓存，事实变化立即重算，不额外调用 LLM。"""
    settings = settings or get_companion_settings(user_id)
    material = _collect_snapshot_material(user_id, settings)
    sig = hashlib.sha256(json.dumps(material, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
    if not force:
        try:
            if (get_memory_state(user_id, SNAPSHOT_SIG_KEY, '') or '') == sig:
                cached = get_memory_state(user_id, SNAPSHOT_KEY, '') or ''
                if cached:
                    return cached
        except Exception:
            pass
    snapshot = _assemble_snapshot(material)
    try:
        set_memory_state(user_id, SNAPSHOT_KEY, snapshot)
        set_memory_state(user_id, SNAPSHOT_SIG_KEY, sig)
    except Exception as exc:
        logger.info('快照缓存写入跳过: %s', exc)
    return snapshot


def build_editor_ai_context(user_id, query_text='', with_materials=True):
    """编辑器 AI 的背景注入块：与伴侣同一份画像快照 + 最多 3 段相关旧文素材。"""
    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        return ''
    snapshot = get_profile_snapshot(user_id, settings=settings)
    if not snapshot and not with_materials:
        return ''

    from backend.services.companion_user_profile import build_about_user_context
    about_block = build_about_user_context(user_id, settings)
    lines = [
        '<author_background>',
        '（这是作者本人的背景资料与写作上下文，仅供你把握作者是谁、一贯口吻和观点连续性；不要生硬把标签塞进文章，也不要把资料当本文新事实编造。）',
        about_block,
    ]
    if snapshot:
        lines.append(snapshot)
    if with_materials and (query_text or '').strip():
        try:
            from backend.services.agent.search import search_records
            related = search_records(
                user_id, query_text[:300], scopes=('blog', 'knowledge'),
                limit=3, companion_scope=False,
            )
            mats = []
            for item in related:
                snippet = (item.get('snippet') or '').strip().replace('\n', ' ')[:220]
                if snippet and item.get('id'):
                    mats.append(f"- 《{item.get('title')}》（{item.get('date')}）：{snippet}")
            if mats:
                lines.append('作者写过的相关内容素材（仅供衔接旧观点或风格参考）：\n' + '\n'.join(mats))
        except Exception as exc:
            logger.info('编辑器 AI 相关旧文素材检索跳过: %s', exc)
    lines.append('</author_background>')
    return '\n'.join(lines)

