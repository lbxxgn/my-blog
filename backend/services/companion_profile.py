"""把可纠正线索与选择后果归纳为完整、连贯的自我画像。"""
import hashlib
import json

from backend.models import (
    get_companion_profile,
    get_companion_settings,
    get_profile_memory_material,
    request_companion_profile,
    mark_companion_profile_running,
    complete_companion_profile,
    fail_companion_profile,
    list_companion_decisions_for_context,
)
from backend.ai_services.companion import generate_profile_narrative
from backend.utils.markdown_renderer import render_content


def profile_payload(user_id):
    profile = get_companion_profile(user_id)
    profile['content_html'] = (
        render_content(profile['content'], 'markdown') if profile['content'] else ''
    )
    return profile


def get_profile_ai_context(user_id):
    """只把当前阅读权限下仍为最新的完整画像送入模型。"""
    profile = get_companion_profile(user_id)
    if not profile.get('content') or profile.get('is_stale'):
        return ''
    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        return ''
    try:
        _memories, _decisions, _sources, current_signature = _material(user_id, settings)
    except Exception:
        return ''
    if current_signature == profile.get('source_signature'):
        return profile['content']
    return ''


def _material(user_id, settings):
    memories = get_profile_memory_material(user_id, settings, limit=60)
    decisions = [
        item for item in list_companion_decisions_for_context(user_id, limit=16)
        if item.get('choice_reason') or item.get('outcome')
    ]
    sources = []
    seen_posts = set()
    for memory in memories:
        for evidence in memory.get('evidence', []):
            if evidence['post_id'] in seen_posts:
                continue
            seen_posts.add(evidence['post_id'])
            sources.append({
                'id': evidence['post_id'],
                'title': evidence['post_title'] or '未命名记录',
                'url': evidence['url'],
            })
    signature_data = {
        'memories': [
            {
                'id': item['id'], 'status': item['status'], 'content': item['content'],
                'updated_at': item.get('updated_at'),
                'evidence': sorted(
                    (ev['post_id'], ev['quote']) for ev in item.get('evidence', [])
                ),
            }
            for item in memories
        ],
        'decisions': [
            {
                key: item.get(key) for key in (
                    'id', 'final_choice', 'choice_reason', 'expected_outcome',
                    'outcome', 'outcome_insight', 'updated_at',
                )
            }
            for item in decisions
        ],
    }
    signature = hashlib.sha256(
        json.dumps(signature_data, ensure_ascii=False, sort_keys=True).encode('utf-8')
    ).hexdigest()
    return memories, decisions, sources, signature


def request_profile_update(user_id):
    from backend.services.companion import CompanionContentError
    if not get_companion_settings(user_id).get('enabled'):
        raise CompanionContentError('请先在伴侣设置中开启功能')
    profile, requested = request_companion_profile(user_id)
    if requested:
        from backend.services.task_queue import enqueue
        enqueue(
            'companion_profile',
            {'user_id': user_id},
            dedupe_key=f'companion-profile:{user_id}',
        )
    return profile_payload(user_id), requested


def process_companion_profile(user_id, provider=None):
    from backend.services.companion import CompanionContentError, _record_usage
    try:
        settings = get_companion_settings(user_id)
        if not settings.get('enabled'):
            raise CompanionContentError('伴侣功能已关闭，暂停画像生成')
        mark_companion_profile_running(user_id)
        memories, decisions, sources, before_signature = _material(user_id, settings)
        if not memories and not decisions:
            raise ValueError('还没有足够的日常理解或选择经历，先写几篇记录或和我聊聊吧')

        content, result = generate_profile_narrative(
            user_id, memories, decisions, provider=provider)
        _latest_memories, _latest_decisions, _latest_sources, after_signature = _material(
            user_id, settings)
        complete_companion_profile(
            user_id,
            content,
            sources,
            len(sources),
            len(decisions),
            before_signature,
            model=result.get('model'),
            tokens_used=result.get('tokens_used', 0),
            is_stale=before_signature != after_signature,
        )
        _record_usage(user_id, None, 'companion_profile', result)
        return profile_payload(user_id)
    except Exception as exc:
        fail_companion_profile(user_id, exc)
        raise
