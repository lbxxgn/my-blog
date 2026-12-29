"""个人成长伴侣的每月自我理解回顾。"""

import re
from datetime import datetime

from backend.models import (
    get_db_context,
    get_companion_settings,
    request_companion_review,
    complete_companion_review,
    fail_companion_review,
)
from backend.models.companion_memory import list_agent_memories
from backend.services.companion.conversation import CompanionContentError
from backend.services.companion.conversation import _scope_conditions
from backend.services.companion.conversation import _prepare_post
from backend.services.companion.conversation import _source_payload
from backend.services.companion.conversation import _record_usage
from backend.services.companion.llm import generate_monthly_review_content
from backend.utils.timezone import LOCAL_OFFSET, local_now


def current_companion_period():
    return local_now().strftime('%Y-%m')


def validate_companion_period(period):
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', period or ''):
        raise ValueError('无效月份，格式应为 YYYY-MM')
    return period


def list_period_posts(user_id, period):
    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        raise CompanionContentError('请先在伴侣设置中开启功能')
    year, month = (int(part) for part in period.split('-'))
    local_start = datetime(year, month, 1)
    local_end = datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)
    start_utc = (local_start - LOCAL_OFFSET).strftime('%Y-%m-%d %H:%M:%S')
    end_utc = (local_end - LOCAL_OFFSET).strftime('%Y-%m-%d %H:%M:%S')
    conditions, params = _scope_conditions(settings, user_id=user_id, longterm=True)
    conditions.extend(('author_id = ?', 'created_at >= ?', 'created_at < ?'))
    params.extend((user_id, start_utc, end_utc))
    with get_db_context() as conn:
        rows = conn.execute(
            f'''
            SELECT * FROM posts
            WHERE {' AND '.join(conditions)}
            ORDER BY created_at, id
            ''',
            params,
        ).fetchall()
    return [_prepare_post(row) for row in rows]


def request_monthly_review(user_id, period=None):
    period = validate_companion_period(period or current_companion_period())
    review, requested = request_companion_review(user_id, period)
    if requested:
        from backend.services.task_queue import enqueue
        enqueue(
            'companion_monthly',
            {'user_id': user_id, 'period': period},
            dedupe_key=f'companion-monthly:{user_id}:{period}', priority=2,
        )
    return review, requested


def _review_memories(user_id, settings):
    """月度回顾使用资料卡与当前有效的长期记忆（相处规则不算对作者的理解）。"""
    items = []
    preferred_name = (settings.get('preferred_name') or '').strip()
    if preferred_name:
        items.append(f"希望被称呼：{preferred_name}")
    about_user = (settings.get('about_user') or '').strip()
    if about_user:
        items.append(f"关于我：{about_user}")
    for memory in list_agent_memories(user_id, status='active', limit=40):
        content = (memory.get('content') or '').strip()
        if content and memory.get('category') != 'style':
            items.append(content)
    return items


def process_monthly_review(user_id, period, provider=None):
    period = validate_companion_period(period)
    try:
        settings = get_companion_settings(user_id)
        posts = list_period_posts(user_id, period)
        if not posts:
            content = (
                '## 本月反复出现的主题\n\n本月当前阅读范围内没有日常记录。\n\n'
                '## 矛盾与变化\n\n现有记录还不足以判断。\n\n'
                '## 对自己的新理解\n\n现有记录还不足以判断。\n\n'
                '## 继续观察的问题\n\n下一次值得记录的时刻，会是什么？'
            )
            return complete_companion_review(user_id, period, content, [], 0)

        content, result = generate_monthly_review_content(
            user_id,
            period,
            posts,
            _review_memories(user_id, settings),
            provider=provider,
        )
        used_posts = posts[:30]
        sources = [_source_payload(post) for post in used_posts]
        review = complete_companion_review(
            user_id,
            period,
            content,
            sources,
            len(used_posts),
            model=result.get('model'),
            tokens_used=result.get('tokens_used', 0),
        )
        _record_usage(user_id, None, 'companion_monthly_review', result)
        return review
    except Exception as exc:
        fail_companion_review(user_id, period, exc)
        raise
