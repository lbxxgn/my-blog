"""个人伴侣的全屏对话、后台管理配置与私密 API。 - pages"""

import logging
from flask import flash, jsonify, render_template, request, session
from backend.models import (
    get_all_categories,
    get_all_tags,
    list_companion_user_assertions,
    list_companion_hypotheses,
    list_companion_profile_versions,
)
from backend.auth_decorators import login_required
from backend.models import (
    get_companion_settings,
    update_companion_settings,
    get_user_ai_config,
    list_companion_reviews,
)
from backend.services.companion import (
    CompanionContentError,
    get_companion_post,
)
from backend.services.companion_review import (
    current_companion_period,
)
from backend.services.companion_profile import profile_payload
from backend.utils.markdown_renderer import render_content

from .blueprint import (
    companion_bp,
)

logger = logging.getLogger(__name__)


def _ai_configured(user_id):
    config = get_user_ai_config(user_id)
    return bool(config and config.get('ai_tag_generation_enabled') and config.get('ai_api_key'))


def _pending_migration_versions():
    """返回尚未执行的数据库迁移版本号；无法查询时不误判为待迁移。"""
    try:
        from backend.migrations import MIGRATIONS
        from backend.models import get_db_context
        with get_db_context() as conn:
            applied = {row[0] for row in conn.execute('SELECT version FROM schema_migrations').fetchall()}
    except Exception as exc:
        logger.warning('查询数据库迁移状态失败: %s', exc)
        return []
    return [item[0] for item in MIGRATIONS if item[0] not in applied]


def _fallback_profile(user_id):
    return {
        'user_id': user_id, 'status': 'unavailable', 'content': '', 'content_html': '',
        'sources': [], 'source_count': 0, 'decision_count': 0, 'memory_count': 0,
        'profile_card_count': 0, 'is_stale': False, 'paragraphs': [],
        'change_summary': [], 'error': None, 'updated_at': None, 'material_summary': '',
    }


def _review_for_page(review):
    review = dict(review)
    review['content_html'] = (
        render_content(review['content'], 'markdown')
        if review['status'] == 'done' else ''
    )
    return review


@companion_bp.route('/companion')
@login_required
def companion_page():
    """全屏沉浸空间，只承载对话、决策陪伴与完整画像。"""
    user_id = session['user_id']
    settings = get_companion_settings(user_id)
    selected_post = None
    post_id = request.args.get('post_id', type=int)
    if post_id and settings.get('enabled'):
        try:
            selected_post = get_companion_post(user_id, post_id, settings=settings)
        except CompanionContentError as exc:
            flash(str(exc), 'error')
    pending_migrations = _pending_migration_versions()
    if pending_migrations:
        profile = _fallback_profile(user_id)
        hypotheses = []
        profile_versions = []
        selected_post = None
    else:
        profile = profile_payload(user_id)
        hypotheses = list_companion_hypotheses(
            user_id, statuses=['supported', 'confirmed', 'contested'], limit=30)
        profile_versions = list_companion_profile_versions(user_id, limit=6)
    return render_template(
        'companion.html',
        settings=settings,
        selected_post=selected_post,
        profile=profile,
        hypotheses=hypotheses,
        profile_versions=profile_versions,
        migration_pending=pending_migrations,
        ai_configured=_ai_configured(user_id),
    )


@companion_bp.route('/admin/companion')
@login_required
def companion_admin_page():
    """管理后台中的伴侣配置、原始线索纠正与理解维护。"""
    user_id = session['user_id']
    pending_migrations = _pending_migration_versions()
    if pending_migrations:
        return render_template(
            'admin/companion.html',
            settings=get_companion_settings(user_id),
            profile=_fallback_profile(user_id),
            reviews=[],
            current_period=current_companion_period(),
            ai_configured=_ai_configured(user_id),
            categories=get_all_categories(post_type='blog', only_with_posts=True, space='blog'),
            tags=get_all_tags(post_type='blog'),
            assertions=[], hypotheses=[], profile_versions=[],
            migration_pending=pending_migrations,
        )
    return render_template(
        'admin/companion.html',
        settings=get_companion_settings(user_id),
        profile=profile_payload(user_id),
        reviews=[_review_for_page(item) for item in list_companion_reviews(user_id)],
        current_period=current_companion_period(),
        ai_configured=_ai_configured(user_id),
        categories=get_all_categories(post_type='blog', only_with_posts=True, space='blog'),
        tags=get_all_tags(post_type='blog'),
        assertions=list_companion_user_assertions(user_id, active_only=False, limit=100),
        hypotheses=list_companion_hypotheses(
            user_id, statuses=['supported', 'confirmed', 'contested'], limit=30),
        profile_versions=list_companion_profile_versions(user_id, limit=6),
        migration_pending=[],
    )


@companion_bp.route('/api/companion/settings', methods=['POST'])
@login_required
def api_companion_settings():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    current = get_companion_settings(session['user_id'])
    for key in ('excluded_category_ids', 'excluded_tag_ids'):
        if key in data and not isinstance(data[key], list):
            return jsonify({'success': False, 'error': f'{key} 应为 ID 数组'}), 400
    for key in ('persona_prompt', 'chat_thinking_level', 'chat_model', 'fast_model', 'reason_model', 'preferred_name', 'about_user', 'vision_enabled'):
        if key == 'vision_enabled' and isinstance(data.get(key), bool):
            continue
        if key in data and not isinstance(data[key], str):
            return jsonify({'success': False, 'error': f'{key} 应为字符串'}), 400
    try:
        settings = update_companion_settings(
            session['user_id'],
            enabled=bool(data.get('enabled', current['enabled'])),
            include_private=bool(data.get('include_private', current['include_private'])),
            include_unpublished=bool(data.get('include_unpublished', current['include_unpublished'])),
            excluded_category_ids=data.get('excluded_category_ids', current['excluded_category_ids']),
            excluded_tag_ids=data.get('excluded_tag_ids', current['excluded_tag_ids']),
            proactive_enabled=bool(data.get('proactive_enabled', current.get('proactive_enabled', True))),
            persona_prompt=data.get('persona_prompt', current.get('persona_prompt', '')),
            chat_thinking_level=data.get('chat_thinking_level', current.get('chat_thinking_level', 'auto')),
            chat_model=data.get('chat_model', current.get('chat_model', '')),
            fast_model=data.get('fast_model', current.get('fast_model', '')),
            reason_model=data.get('reason_model', current.get('reason_model', '')),
            preferred_name=data.get('preferred_name', current.get('preferred_name', '')),
            about_user=data.get('about_user', current.get('about_user', '')),
            vision_enabled=data.get('vision_enabled', current.get('vision_enabled', 'auto')),
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({'success': True, 'settings': settings})
