"""个人成长伴侣：只处理当前用户的博客文章与笔记，不读取知识库。"""

import hashlib
import logging

from backend.models import (
    get_db_context,
    get_companion_settings,
    get_user_ai_config,
    get_memory_context,
    save_memory_candidate,
    get_companion_analysis_hash,
    mark_companion_post_analyzed,
    get_or_create_conversation,
    get_or_create_general_conversation,
    get_general_conversation,
    get_conversation_for_post,
    get_companion_conversation,
    add_companion_message,
    list_companion_messages,
    save_ai_tag_history,
    list_companion_decisions_for_context,
)
from backend.services.companion_profile import get_profile_ai_context
from backend.utils.text import strip_html_tags, truncate_text
from backend.ai_services.companion import (
    extract_memory_candidates,
    generate_post_response,
    generate_general_response,
)

logger = logging.getLogger(__name__)

MEMORY_KINDS = {'experience', 'preference', 'theme', 'pattern', 'change'}
CHAT_MODES = {'chat', 'understand', 'clarify', 'perspective', 'decision'}


class CompanionContentError(Exception):
    pass


def _scope_conditions(settings):
    conditions = ["post_type = 'blog'", "type IN ('post', 'note')", 'deleted_at IS NULL']
    if not settings.get('include_unpublished'):
        conditions.append('is_published = 1')
    if not settings.get('include_private'):
        conditions.append("access_level = 'public'")
    return conditions


def _prepare_post(row):
    post = dict(row)
    post['text'] = strip_html_tags(post.get('content'))
    post['excerpt'] = truncate_text(post.get('content'), 160)
    post['url'] = f"/post/{post['id']}"
    return post


def get_companion_post(user_id, post_id, settings=None):
    settings = settings or get_companion_settings(user_id)
    if not settings.get('enabled'):
        raise CompanionContentError('请先在伴侣设置中开启功能')
    conditions = _scope_conditions(settings)
    conditions.extend(('id = ?', 'author_id = ?'))
    with get_db_context() as conn:
        row = conn.execute(
            f"SELECT * FROM posts WHERE {' AND '.join(conditions)}",
            (post_id, user_id),
        ).fetchone()
    if not row:
        raise CompanionContentError('记录不存在，或当前内容范围不允许伴侣读取')
    return _prepare_post(row)


def list_companion_posts(user_id, limit=50):
    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        return []
    conditions = _scope_conditions(settings)
    conditions.append('author_id = ?')
    with get_db_context() as conn:
        rows = conn.execute(
            f'''
            SELECT id, title, content, type, access_level, is_published, created_at
            FROM posts WHERE {' AND '.join(conditions)}
            ORDER BY created_at DESC, id DESC LIMIT ?
            ''',
            (user_id, min(max(int(limit), 1), 100)),
        ).fetchall()
    return [_prepare_post(row) for row in rows]


def _content_hash(post):
    return hashlib.sha256(
        f"{post.get('title') or ''}\n{post['text']}".encode('utf-8')
    ).hexdigest()


def _record_usage(user_id, post_id, action, result):
    ai_config = get_user_ai_config(user_id) or {}
    save_ai_tag_history(
        user_id=user_id,
        post_id=post_id,
        action=action,
        provider=ai_config.get('ai_provider'),
        model_used=result.get('model'),
        tokens_used=result.get('tokens_used', 0),
        input_tokens=result.get('input_tokens', 0),
        output_tokens=result.get('output_tokens', 0),
        cost=result.get('cost'),
        currency=result.get('currency', 'USD'),
        result_preview='',
    )


def analyze_post(user_id, post_id, provider=None):
    settings = get_companion_settings(user_id)
    post = get_companion_post(user_id, post_id, settings=settings)
    content_hash = _content_hash(post)
    if get_companion_analysis_hash(user_id, post_id) == content_hash:
        return {'success': True, 'skipped': True, 'created': 0, 'memories': []}

    candidates = []
    result = None
    if len(post['text']) >= 20:
        candidates, result = extract_memory_candidates(
            post,
            get_memory_context(user_id, settings=settings),
            provider=provider,
        )

    saved = []
    source_text = ' '.join(post['text'].split())
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        kind = candidate.get('kind')
        content = ' '.join(str(candidate.get('content') or '').split()).strip()
        quote = ' '.join(str(candidate.get('quote') or '').split()).strip()
        if kind not in MEMORY_KINDS or not content or len(content) > 300:
            continue
        if not quote or len(quote) > 500 or quote not in source_text:
            logger.warning('伴侣记忆因原文引用不匹配被丢弃: user=%s post=%s', user_id, post_id)
            continue
        memory_id = save_memory_candidate(user_id, kind, content, post_id, quote)
        saved.append(memory_id)

    mark_companion_post_analyzed(user_id, post_id, content_hash)
    if result:
        _record_usage(user_id, post_id, 'companion_extract', result)
    return {'success': True, 'skipped': False, 'created': len(saved), 'memories': saved}


def enqueue_recent_analysis(user_id, limit=10):
    posts = list_companion_posts(user_id, limit=limit)
    from backend.services.task_queue import enqueue
    queued = 0
    for post in posts:
        content_hash = hashlib.sha256(
            f"{post.get('title') or ''}\n{post['text']}".encode('utf-8')
        ).hexdigest()
        if get_companion_analysis_hash(user_id, post['id']) == content_hash:
            continue
        task_id = enqueue(
            'companion_extract',
            {'user_id': user_id, 'post_id': post['id']},
            dedupe_key=f"companion:{user_id}:{post['id']}:{content_hash[:12]}",
        )
        if task_id:
            queued += 1
    return {'queued': queued, 'eligible': len(posts)}


def conversation_payload(user_id, post_id, limit=100):
    conversation = get_conversation_for_post(user_id, post_id)
    if not conversation:
        return {'conversation_id': None, 'messages': []}
    safe_limit = min(max(int(limit), 1), 100)
    return {
        'conversation_id': conversation['id'],
        'messages': list_companion_messages(conversation['id'], limit=safe_limit),
    }


def chat_about_post(user_id, post_id, message='', mode='understand', provider=None):
    if mode not in CHAT_MODES:
        raise ValueError('不支持的交流方式')
    message = (message or '').strip()
    if len(message) > 4000:
        raise ValueError('这条消息不能超过 4000 字')
    settings = get_companion_settings(user_id)
    post = get_companion_post(user_id, post_id, settings=settings)
    conversation = get_or_create_conversation(
        user_id, post_id, f"关于《{post['title'] or '未命名记录'}》的对话")

    history = list_companion_messages(conversation['id'], limit=12)
    if not message and history:
        return {
            'conversation_id': conversation['id'],
            'answer': next((item['content'] for item in reversed(history)
                            if item['role'] == 'assistant'), ''),
            'messages': history,
            'existing': True,
        }

    answer, result = generate_post_response(
        post,
        get_memory_context(user_id, settings=settings),
        history,
        message=message,
        mode=mode,
        provider=provider,
        profile=get_profile_ai_context(user_id),
    )
    if message:
        add_companion_message(conversation['id'], 'user', message)
    add_companion_message(conversation['id'], 'assistant', answer)
    _record_usage(user_id, post_id, 'companion_chat', result)
    return {
        'conversation_id': conversation['id'],
        'answer': answer,
        'messages': list_companion_messages(conversation['id']),
        'existing': False,
    }


def get_owned_conversation(user_id, conversation_id):
    conversation = get_companion_conversation(user_id, conversation_id)
    if not conversation:
        raise CompanionContentError('对话不存在')
    if conversation['post_id'] is not None:
        get_companion_post(user_id, conversation['post_id'])
    elif not get_companion_settings(user_id)['enabled']:
        raise CompanionContentError('请先在伴侣设置中开启功能')
    return conversation



def _source_payload(post):
    source = {
        'id': post['id'],
        'title': post['title'],
        'url': post['url'],
        'excerpt': post['excerpt'],
        'created_at': post['created_at'],
    }
    if post.get('similarity') is not None:
        source['score'] = post['similarity']
    return source


def find_related_records(user_id, query, exclude_post_id=None, limit=4):
    """按语义查找历史日常记录；未启用或失败时用最近记录兜底。"""
    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        return []
    records = []
    seen = {exclude_post_id} if exclude_post_id else set()

    try:
        from backend.ai_services.embeddings import embed_text, get_embedding_config
        from backend.models.embeddings import search_similar

        config = get_embedding_config(user_id)
        if config and config.get('enabled') and config.get('api_key'):
            vector = embed_text((query or '')[:2000], config)
            matches = search_similar(vector, top_k=max(limit * 4, 12), source_types=['post'])
            for _source_type, post_id, score in matches:
                if post_id in seen:
                    continue
                try:
                    post = get_companion_post(user_id, post_id, settings=settings)
                except CompanionContentError:
                    continue
                post['similarity'] = round(float(score), 3)
                records.append(post)
                seen.add(post_id)
                if len(records) >= limit:
                    break
    except Exception as exc:
        logger.info('伴侣语义检索不可用，改用最近记录: user=%s error=%s', user_id, exc)

    if len(records) < limit:
        for post in list_companion_posts(user_id, limit=20):
            if post['id'] in seen:
                continue
            records.append(post)
            seen.add(post['id'])
            if len(records) >= limit:
                break
    return records


def general_conversation_payload(user_id, limit=100):
    conversation = get_general_conversation(user_id)
    if not conversation:
        return {'conversation_id': None, 'messages': []}
    safe_limit = min(max(int(limit), 1), 100)
    return {
        'conversation_id': conversation['id'],
        'messages': list_companion_messages(conversation['id'], limit=safe_limit),
    }


def _decision_history_context(user_id, limit=6):
    lines = []
    for item in list_companion_decisions_for_context(user_id, limit=limit):
        line = (
            f"- 情境：{item['situation'][:300]}；当时选择：{item['final_choice'][:120]}；"
            f"理由：{item['choice_reason'][:240] or '未记录'}；"
            f"预期：{item['expected_outcome'][:240] or '未记录'}"
        )
        if item.get('outcome'):
            line += (
                f"；实际结果：{item['outcome'][:350]}；"
                f"回看启发：{item.get('outcome_insight') or '未归纳'}"
            )
        lines.append(line)
    return '\n'.join(lines)


def chat_general(user_id, message, mode='understand', provider=None, compact=False):
    if mode not in CHAT_MODES:
        raise ValueError('不支持的交流方式')
    message = (message or '').strip()
    if not message:
        raise ValueError('请先写下想聊的内容')
    if len(message) > 4000:
        raise ValueError('这条消息不能超过 4000 字')
    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        raise CompanionContentError('请先在伴侣设置中开启功能')

    conversation = get_or_create_general_conversation(user_id)
    history = list_companion_messages(conversation['id'], limit=12)
    related = find_related_records(user_id, message, limit=6 if mode == 'decision' else 4)
    answer, result = generate_general_response(
        user_id,
        get_memory_context(user_id, settings=settings),
        history,
        message,
        related,
        mode=mode,
        provider=provider,
        profile=get_profile_ai_context(user_id),
        decision_context=_decision_history_context(user_id),
        compact=bool(compact),
    )
    sources = [_source_payload(post) for post in related]
    add_companion_message(conversation['id'], 'user', message)
    add_companion_message(conversation['id'], 'assistant', answer, sources=sources)
    _record_usage(user_id, None, 'companion_general_chat', result)
    return {
        'conversation_id': conversation['id'],
        'answer': answer,
        'sources': sources,
        'messages': list_companion_messages(conversation['id'], limit=20 if compact else 100),
    }
