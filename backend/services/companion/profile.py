"""把正式断言、回路/章节与独特结果、选择后果归纳成带段落依据的完整画像（只给用户本人阅读）。"""
import hashlib
import json
from datetime import timedelta

from backend.models import (
    get_companion_profile,
    get_companion_settings,
    list_companion_assertions_for_ai,
    list_companion_hypotheses,
    mark_companion_profile_running,
    complete_companion_profile,
    fail_companion_profile,
    list_companion_decisions_for_context,
    get_db_context,
)
from backend.services.companion.llm import generate_profile_narrative
from backend.models.companion_memory import list_agent_memories
from backend.utils.markdown_renderer import render_content
from backend.utils.timezone import local_now


def profile_payload(user_id):
    profile = get_companion_profile(user_id)
    profile['content_html'] = (
        render_content(profile['content'], 'markdown') if profile['content'] else ''
    )
    paragraphs = []
    for item in profile.get('paragraphs') or []:
        if not isinstance(item, dict) or not item.get('text'):
            continue
        paragraphs.append({
            **item,
            'html': render_content(item['text'], 'markdown'),
        })
    if not paragraphs and profile['content']:
        paragraphs = [{
            'text': profile['content'],
            'html': profile['content_html'],
            'sources': profile.get('sources') or [],
            'counter_sources': [],
            'notes': [],
        }]
    profile['paragraphs'] = paragraphs
    parts = []
    if profile.get('profile_card_count'):
        parts.append('资料卡')
    if profile.get('memory_count'):
        parts.append(f"{profile['memory_count']} 条记忆")
    if profile.get('source_count'):
        parts.append(f"{profile['source_count']} 篇记录")
    if profile.get('decision_count'):
        parts.append(f"{profile['decision_count']} 段选择")
    profile['material_summary'] = '、'.join(parts)
    try:
        from backend.services.agent.context import get_profile_snapshot
        profile['snapshot_text'] = get_profile_snapshot(user_id)
    except Exception:
        profile['snapshot_text'] = ''
    return profile


def get_profile_ai_context(user_id):
    """兼容保留：校验画像来源签名与权限是否仍有效。对话与决策提示词均不再读取完整画像。"""
    profile = get_companion_profile(user_id)
    if not profile.get('content') or profile.get('is_stale'):
        return ''
    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        return ''
    try:
        material = _material(user_id, settings)
    except Exception:
        return ''
    if material['signature'] == profile.get('source_signature'):
        return profile['content']
    return ''


def _material(user_id, settings):
    assertions = sorted(
        list_companion_assertions_for_ai(user_id, settings, limit=80), key=lambda item: item['id'])
    hypotheses = sorted(
        list_companion_hypotheses(
            user_id, statuses=['supported', 'confirmed', 'contested'], limit=80, settings=settings),
        key=lambda item: item['id'],
    )
    cutoff = (local_now().date() - timedelta(days=45)).isoformat()
    hypotheses = [
        item for item in hypotheses
        if not (item['horizon'] == 'current' and (item.get('last_observed_at') or '') < cutoff)
    ]
    decisions = [
        item for item in list_companion_decisions_for_context(user_id, limit=16)
        if item.get('choice_reason') or item.get('outcome')
    ]
    # "style" 是相处方式要求（例如少用反问句），属于交流规则，不是“你是谁”的画像材料。
    agent_memories = [
        item for item in list_agent_memories(user_id, status='active', limit=120)
        if (item.get('content') or '').strip() and item.get('category') != 'style'
    ]
    user_profile = {
        'preferred_name': (settings.get('preferred_name') or '').strip(),
        'about_user': (settings.get('about_user') or '').strip(),
    }

    sources = []
    seen_posts = set()
    for hyp in hypotheses:
        for ev in hyp.get('evidence', []):
            if ev['polarity'] == 'counter' or ev['post_id'] in seen_posts:
                continue
            seen_posts.add(ev['post_id'])
            sources.append({
                'id': ev['post_id'],
                'title': ev.get('post_title') or '未命名记录',
                'url': ev.get('url') or f"/post/{ev['post_id']}",
            })

    signature_data = {
        'assertions': [
            {
                'id': item['id'], 'content': item.get('content'), 'source': item['source'],
                'prompt_suppressed': item.get('prompt_suppressed'), 'updated_at': item.get('updated_at'),
            }
            for item in assertions
        ],
        'hypotheses': [
            {
                key: item.get(key) for key in (
                    'id', 'status', 'basis_kind', 'statement', 'scope_condition', 'horizon',
                    'confidence_level', 'support_count', 'counter_count', 'independent_days',
                    'last_observed_at', 'hypothesis_kind', 'loop', 'exception_count', 'last_exception_at',
                )
            } | {
                'evidence': sorted(
                    (ev['post_id'], ev['quote'], ev['polarity'], ev['observed_at'])
                    for ev in item.get('evidence', [])
                ) + sorted(
                    (ev['post_id'], ev['quote'], 'exception', ev['observed_at'])
                    for ev in item.get('exception_evidence', [])
                )
            }
            for item in hypotheses
        ],
        'decisions': [
            {
                key: item.get(key) for key in (
                    'id', 'final_choice', 'choice_reason', 'expected_outcome',
                    'outcome', 'outcome_insight', 'updated_at', 'falsifier_signal',
                )
            }
            for item in decisions
        ],
        'agent_memories': [
            {
                'id': item.get('id'), 'content': item.get('content'),
                'category': item.get('category'), 'pinned': item.get('pinned'),
                'updated_at': item.get('updated_at'),
            }
            for item in agent_memories
        ],
        'user_profile': user_profile,
    }
    signature = hashlib.sha256(
        json.dumps(signature_data, ensure_ascii=False, sort_keys=True).encode('utf-8')
    ).hexdigest()
    return {
        'assertions': assertions,
        'hypotheses': hypotheses,
        'decisions': decisions,
        'agent_memories': agent_memories,
        'user_profile': user_profile,
        'sources': sources,
        'signature': signature,
    }


def mark_profile_pipeline_pending(user_id):
    with get_db_context() as conn:
        conn.execute(
            '''
            INSERT INTO companion_profile (user_id, status, is_stale, error)
            VALUES (?, 'pending', 1, NULL)
            ON CONFLICT(user_id) DO UPDATE SET
                status = 'pending', is_stale = 1, error = NULL
            ''',
            (user_id,),
        )


def request_profile_update(user_id):
    from backend.services.companion.conversation import CompanionContentError
    if not get_companion_settings(user_id).get('enabled'):
        raise CompanionContentError('请先在伴侣设置中开启功能')
    mark_profile_pipeline_pending(user_id)
    from backend.services.task_queue import enqueue
    task_id = enqueue(
        'companion_profile',
        {'user_id': user_id},
        dedupe_key=f'companion-profile:{user_id}',
        priority=4,
    )
    if not task_id:
        expedite_profile_task(user_id)
    return profile_payload(user_id), bool(task_id)


def expedite_profile_task(user_id):
    with get_db_context() as conn:
        conn.execute(
            "UPDATE background_tasks SET run_after = datetime('now') WHERE kind = 'companion_profile' AND dedupe_key = ? AND status = 'pending'",
            (f'companion-profile:{user_id}',),
        )


def _resolve_paragraphs(raw_paragraphs, material):
    hyp_map = {item['id']: item for item in material['hypotheses']}
    assertion_map = {item['id']: item for item in material['assertions']}
    resolved = []
    for item in raw_paragraphs:
        sources, counters, notes = [], [], []
        for ref in item.get('evidence_refs', []):
            if ref.startswith('h:'):
                try:
                    hyp = hyp_map.get(int(ref[2:]))
                except ValueError:
                    hyp = None
                if not hyp:
                    continue
                positive_evs = [e for e in hyp['evidence'] if e['polarity'] == 'support'][:4]
                positive_evs += (hyp.get('exception_evidence') or [])[:2]
                for ev in positive_evs:
                    source = {'id': ev['post_id'], 'title': ev.get('post_title') or '未命名记录', 'url': ev.get('url') or f"/post/{ev['post_id']}"}
                    if all(s['id'] != source['id'] for s in sources):
                        sources.append(source)
                for ev in [e for e in hyp['evidence'] if e['polarity'] == 'counter'][:3]:
                    source = {'id': ev['post_id'], 'title': ev.get('post_title') or '未命名记录', 'url': ev.get('url') or f"/post/{ev['post_id']}"}
                    if all(s['id'] != source['id'] for s in counters):
                        counters.append(source)
                notes.append(f"依据假设：{hyp['statement'][:120]}")
            elif ref.startswith('a:'):
                try:
                    assertion = assertion_map.get(int(ref[2:]))
                except ValueError:
                    assertion = None
                if assertion and assertion.get('content'):
                    notes.append(f"你的直接表达：{assertion['content'][:140]}")
        resolved.append({
            'text': item['text'],
            'sources': sources,
            'counter_sources': counters,
            'notes': notes[:4],
        })
    return resolved


def process_companion_profile(user_id, provider=None):
    from backend.services.companion.conversation import CompanionContentError
    from backend.services.companion.conversation import _record_usage
    try:
        settings = get_companion_settings(user_id)
        if not settings.get('enabled'):
            raise CompanionContentError('伴侣功能已关闭，暂停画像生成')
        mark_companion_profile_running(user_id)
        material = _material(user_id, settings)
        has_material = (
            material['assertions'] or material['hypotheses'] or material['decisions']
            or material['agent_memories'] or material['user_profile']['about_user']
            or material['user_profile']['preferred_name']
        )
        if not has_material:
            raise ValueError('还没有可以整理的内容；先在“我是谁”写一点，或聊几句让我记住一些事')

        previous = get_companion_profile(user_id)
        content, result = generate_profile_narrative(
            user_id, material['agent_memories'], material['decisions'], provider=provider,
            assertions=material['assertions'], hypotheses=material['hypotheses'],
            previous_change_summary=previous.get('change_summary') or [],
            user_profile=material['user_profile'],
        )
        after_material = _material(user_id, settings)
        paragraphs = _resolve_paragraphs(result.get('paragraphs') or [], material)
        sources = []
        for paragraph in paragraphs:
            for source in paragraph['sources']:
                if all(s['id'] != source['id'] for s in sources):
                    sources.append(source)
        if not sources:
            sources = material['sources']

        profile_card_count = 1 if (
            material['user_profile']['about_user'] or material['user_profile']['preferred_name']
        ) else 0
        memory_count = len(material['agent_memories'])
        complete_companion_profile(
            user_id,
            content,
            sources,
            len(sources),
            len(material['decisions']),
            material['signature'],
            model=result.get('model'),
            tokens_used=result.get('tokens_used', 0),
            is_stale=material['signature'] != after_material['signature'],
            paragraphs=paragraphs,
            change_summary=result.get('change_summary') or [],
            trigger_summary=f"综合 {profile_card_count} 份资料卡、{len(material['assertions'])} 条用户表达、{len(material['hypotheses'])} 条验证假设、{memory_count} 条记忆与 {len(material['decisions'])} 段选择经历",
            memory_count=memory_count,
            profile_card_count=profile_card_count,
        )
        _record_usage(user_id, None, 'companion_profile', result)
        return profile_payload(user_id)
    except Exception as exc:
        fail_companion_profile(user_id, exc)
        raise
