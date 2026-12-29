"""伴侣“活着的理解地图”服务层：议程与语言、盲评隔离上下文、误读自检、里程碑与低频主动回看。 - context"""

import logging
import re
from backend.models import (
    get_companion_settings,
    get_or_create_general_conversation,
    add_companion_message,
    list_companion_messages,
    list_companion_decisions,
    list_companion_threads,
    add_companion_rule,
    upsert_companion_misread,
    list_companion_misreads,
)
from backend.services.companion.understanding import retrieve_evidence_candidates
from backend.services.companion.understanding import _norm
from backend.services.companion.understanding import _similar_text
from backend.utils.timezone import local_now

from backend.services.companion.living.signals import MAX_ACTIVE_THREADS

logger = logging.getLogger(__name__)


def _open_threads_with_hypotheses(user_id, settings, limit=3):
    from backend.models import list_companion_hypotheses
    threads = list_companion_threads(user_id, status='active', limit=limit)
    hyps = list_companion_hypotheses(
        user_id, statuses=['candidate', 'supported', 'confirmed', 'contested'], limit=200, settings=settings)
    hyp_map = {item['id']: item for item in hyps}
    for thread in threads:
        thread['hypotheses'] = [
            hyp_map[hid] for hid in thread['hypothesis_ids'] if hid in hyp_map
        ]
    return threads


def build_open_inquiries_text(user_id, settings):
    threads = _open_threads_with_hypotheses(user_id, settings, limit=MAX_ACTIVE_THREADS)
    if not threads:
        return '（暂无正在共同推进的长期问题）'
    lines = []
    for thread in threads:
        line = f"- 长期问题：{thread['question']}"
        if thread.get('next_follow_up_at'):
            line += f"（约定续聊日期：{thread['next_follow_up_at']}）"
        competing = []
        for hyp in thread.get('hypotheses', []):
            tag = '仍在验证的猜想' if hyp['status'] == 'candidate' else f"状态 {hyp['status']}"
            competing.append(f"[{tag}] {hyp['statement']}（适用条件：{hyp.get('scope_condition') or '未限定'}）")
        if competing:
            line += '\n  与此并存的不同可能理解（允许并存，不强行合成一个结论；标注“仍在验证的猜想”的只能当开放可能，不当定论）：' + '；'.join(competing[:3])
        lines.append(line)
    return '\n'.join(lines)


def record_misread_from_correction(user_id, correction_text, mistaken_source='', source_type='correction'):
    correction_text = (correction_text or '').strip()
    mistaken_source = (mistaken_source or '').strip()
    if not correction_text or not mistaken_source:
        return None
    mistaken_frame = mistaken_source[:360]
    if len(mistaken_frame) > 140:
        sentences = [s for s in re.split(r'[。！？\n]', mistaken_source) if s.strip()]
        about_you = [s.strip() for s in sentences if '你' in s][:2]
        if about_you:
            mistaken_frame = '。'.join(about_you)[:360]
        else:
            mistaken_frame = mistaken_source[:280]
    for existing in list_companion_misreads(user_id, active_only=True, limit=80):
        if _similar_text(existing['mistaken_frame'], mistaken_frame) > 0.86:
            mistaken_frame = existing['mistaken_frame']
            break
    return upsert_companion_misread(
        user_id,
        mistaken_frame=mistaken_frame,
        corrected_frame=correction_text[:360],
        user_correction_quote=correction_text[:360],
        source_type=source_type,
    )


def record_bubble_feedback(user_id, content, suppressed_content='', also_rule=False):
    from backend.models import add_companion_user_assertion
    assertion = add_companion_user_assertion(
        user_id, content=content, kind='correction', source='feedback',
        reason_type='user_feedback', suppressed_content=suppressed_content,
    )
    misread = None
    if suppressed_content:
        misread = record_misread_from_correction(
            user_id, content, mistaken_source=suppressed_content, source_type='bubble')
    rule = None
    if also_rule:
        rule = add_companion_rule(
            user_id, rule=content, condition='之后类似交流情境中',
            source_type='explicit', evidence_text=content[:300], priority=5,
        )
    return assertion, misread, rule


def build_blind_context(user_id, message, settings):
    """盲评上下文：只含当前处境原文与权限过滤后的作者原文片段。

    刻意不读取：完整画像、user_assertions、hypotheses、interaction_rules、
    misreads、decision_history（含 AI 回看）、conversation_history（含 AI 历史框架）。
    检索只用当前消息的词做原文召回，不用假设语句去搜证据。
    """
    candidates = retrieve_evidence_candidates(user_id, [message], [], settings, limit=6) if message.strip() else []
    blocks = []
    sources_by_post = {}
    allowed_post_ids = []
    corpus_parts = [message]
    for item in candidates:
        snippet = _norm(item['snippet'])
        if not snippet:
            continue
        blocks.append(
            f"记录 ID {item['id']}｜{item['observed_at']}｜{item.get('title') or '未命名记录'}\n{snippet}"
        )
        allowed_post_ids.append(item['id'])
        sources_by_post[item['id']] = {
            'id': item['id'], 'title': item.get('title') or '未命名记录',
            'url': f"/post/{item['id']}", 'created_at': item['observed_at'],
        }
        corpus_parts.append(snippet)
    text = (
        "<current_situation>\n" + (message.strip() or '（用户希望你对当前这件事独立看一眼）') + "\n</current_situation>\n\n"
        "<raw_factual_records>\n" + ('\n\n'.join(blocks) or '（没有检索到相关的历史原文片段；请只按当前处境逻辑判断并说明信息缺口）') + "\n</raw_factual_records>"
    )
    return {
        'text': text,
        'allowed_post_ids': allowed_post_ids,
        'sources_by_post': sources_by_post,
        'source_corpus': '\n'.join(corpus_parts),
    }


def post_companion_milestone(user_id, milestone_type, title, content, extra_meta=None, marker=None):
    if milestone_type not in ('insight', 'decision', 'experiment', 'review'):
        raise ValueError('无效的里程碑类型')
    conversation = get_or_create_general_conversation(user_id)
    recent = list_companion_messages(conversation['id'], limit=40)
    if marker:
        for item in recent:
            if item.get('kind') == 'milestone' and item.get('meta', {}).get('marker') == marker:
                return None
    meta = {
        'milestone_type': milestone_type,
        'title': title[:120],
        'marker': marker or '',
        'generated_at': local_now().strftime('%Y-%m-%d %H:%M:%S'),
    }
    if extra_meta:
        meta.update(extra_meta)
    return add_companion_message(
        conversation['id'], 'assistant', content, kind='milestone', meta=meta)


def list_open_loop_notes(user_id, settings, limit=3):
    """给全屏“我们最近在弄明白的”轻视角生成 2～3 张便签数据（无 AI 调用）。"""
    notes = []
    threads = _open_threads_with_hypotheses(user_id, settings, limit=MAX_ACTIVE_THREADS)
    for thread in threads[:limit]:
        question_short = thread['question']
        notes.append({
            'type': 'thread', 'id': thread['id'],
            'title': '还在慢慢弄明白',
            'text': question_short,
            'prompt': f'关于「{question_short[:50]}」，最近我又想了想：',
        })
    if len(notes) < limit:
        from backend.models import list_companion_hypotheses
        hyps = list_companion_hypotheses(
            user_id, statuses=['contested'], limit=5, settings=settings)
        for hyp in hyps:
            if len(notes) >= limit:
                break
            notes.append({
                'type': 'contested', 'id': hyp['id'],
                'title': '有个地方我还没拿准',
                'text': f"关于「{hyp['statement'][:45]}」，不同记录里的你还不太一样：到底是什么条件让结果不同？",
                'prompt': f"关于「{hyp['statement'][:45]}」，其实让结果不同的是：",
            })
    if len(notes) < limit:
        today = local_now().strftime('%Y-%m-%d')
        for item in list_companion_decisions(user_id, status='decided', limit=10):
            if len(notes) >= limit:
                break
            if item.get('review_at') and item['review_at'] <= today and not item.get('outcome'):
                notes.append({
                    'type': 'review', 'id': item['id'],
                    'title': '到了约定回看的时刻',
                    'text': f"「{item['title']}」当时预期：{item.get('expected_outcome') or item.get('final_choice')}。后来现实怎样了？",
                    'prompt': f'关于之前那个选择「{item["title"][:40]}」，后来实际发生的是：',
                })
    return notes[:limit]


def list_living_context(user_id):
    settings = get_companion_settings(user_id)
    threads = list_companion_threads(user_id, limit=20)
    return {
        'threads': threads,
        'max_active_threads': MAX_ACTIVE_THREADS,
        'notes': list_open_loop_notes(user_id, settings, limit=3) if settings.get('enabled') else [],
    }
