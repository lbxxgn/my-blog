"""个人成长伴侣页面与私密 API。"""

import logging

from flask import Blueprint, flash, jsonify, render_template, request, session

from backend.auth_decorators import login_required
from backend.logger import log_error
from backend.models import (
    get_companion_settings,
    update_companion_settings,
    list_companion_memories,
    update_companion_memory,
    delete_companion_memory,
    get_user_ai_config,
    list_companion_memory_events,
    get_companion_review,
    list_companion_reviews,
)
from backend.services.companion import (
    CompanionContentError,
    list_companion_posts,
    get_companion_post,
    enqueue_recent_analysis,
    conversation_payload,
    chat_about_post,
    general_conversation_payload,
    chat_general,
)
from backend.services.companion_review import (
    current_companion_period,
    request_monthly_review,
    validate_companion_period,
)
from backend.ai_services.companion import CompanionAINotConfigured
from backend.utils.markdown_renderer import render_content

logger = logging.getLogger(__name__)

companion_bp = Blueprint('companion', __name__)


def _ai_configured(user_id):
    config = get_user_ai_config(user_id)
    return bool(config and config.get('ai_tag_generation_enabled') and config.get('ai_api_key'))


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
    user_id = session['user_id']
    settings = get_companion_settings(user_id)
    posts = list_companion_posts(user_id)
    selected_post = None
    post_id = request.args.get('post_id', type=int)
    if post_id:
        try:
            selected_post = get_companion_post(user_id, post_id)
        except CompanionContentError as exc:
            flash(str(exc), 'error')
    return render_template(
        'companion.html',
        settings=settings,
        posts=posts,
        selected_post=selected_post,
        memories=list_companion_memories(user_id),
        memory_events=list_companion_memory_events(user_id),
        reviews=[_review_for_page(item) for item in list_companion_reviews(user_id)],
        current_period=current_companion_period(),
        ai_configured=_ai_configured(user_id),
    )


@companion_bp.route('/api/companion/settings', methods=['POST'])
@login_required
def api_companion_settings():
    data = request.get_json() or {}
    settings = update_companion_settings(
        session['user_id'],
        enabled=bool(data.get('enabled')),
        include_private=bool(data.get('include_private')),
        include_unpublished=bool(data.get('include_unpublished')),
    )
    return jsonify({'success': True, 'settings': settings})


@companion_bp.route('/api/companion/bootstrap', methods=['POST'])
@login_required
def api_companion_bootstrap():
    user_id = session['user_id']
    if not get_companion_settings(user_id)['enabled']:
        return jsonify({'success': False, 'error': '请先开启伴侣功能'}), 400
    if not _ai_configured(user_id):
        return jsonify({'success': False, 'error': '请先配置对话模型'}), 400
    result = enqueue_recent_analysis(user_id, limit=10)
    return jsonify({'success': True, **result}), 202


@companion_bp.route('/api/companion/memories')
@login_required
def api_companion_memories():
    return jsonify({
        'success': True,
        'memories': list_companion_memories(session['user_id']),
    })


@companion_bp.route('/api/companion/memories/<int:memory_id>', methods=['PATCH'])
@login_required
def api_companion_memory_update(memory_id):
    data = request.get_json() or {}
    status = data.get('status')
    content = data.get('content')
    if content is not None and status is None:
        status = 'confirmed'
    try:
        updated = update_companion_memory(
            session['user_id'], memory_id, status=status, content=content)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if not updated:
        return jsonify({'success': False, 'error': '记忆不存在或没有需要更新的内容'}), 404
    return jsonify({'success': True})


@companion_bp.route('/api/companion/memories/<int:memory_id>', methods=['DELETE'])
@login_required
def api_companion_memory_delete(memory_id):
    if not delete_companion_memory(session['user_id'], memory_id):
        return jsonify({'success': False, 'error': '记忆不存在'}), 404
    return jsonify({'success': True})


@companion_bp.route('/api/companion/conversation')
@login_required
def api_companion_conversation():
    post_id = request.args.get('post_id', type=int)
    if not post_id:
        return jsonify({'success': False, 'error': '缺少记录 ID'}), 400
    try:
        post = get_companion_post(session['user_id'], post_id)
        payload = conversation_payload(session['user_id'], post_id)
    except CompanionContentError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 404
    return jsonify({
        'success': True,
        'post': {
            'id': post['id'], 'title': post['title'], 'url': post['url'],
            'excerpt': post['excerpt'], 'created_at': post['created_at'],
        },
        **payload,
    })


@companion_bp.route('/api/companion/conversation', methods=['POST'])
@login_required
def api_companion_chat():
    data = request.get_json() or {}
    post_id = data.get('post_id')
    if not isinstance(post_id, int) or post_id <= 0:
        return jsonify({'success': False, 'error': '无效的记录 ID'}), 400
    try:
        result = chat_about_post(
            session['user_id'],
            post_id,
            message=data.get('message') or '',
            mode=data.get('mode') or 'understand',
        )
    except (CompanionContentError, CompanionAINotConfigured) as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        log_error(exc, context='个人成长伴侣对话失败', user_id=session['user_id'])
        return jsonify({'success': False, 'error': '伴侣暂时无法回应，请稍后重试'}), 500
    return jsonify({'success': True, **result})


@companion_bp.route('/api/companion/general-conversation', methods=['GET', 'POST'])
@login_required
def api_companion_general_chat():
    user_id = session['user_id']
    if not get_companion_settings(user_id)['enabled']:
        return jsonify({'success': False, 'error': '请先在伴侣设置中开启功能'}), 400
    if request.method == 'GET':
        return jsonify({'success': True, **general_conversation_payload(user_id)})

    data = request.get_json() or {}
    try:
        result = chat_general(
            user_id,
            message=data.get('message') or '',
            mode=data.get('mode') or 'understand',
        )
    except (CompanionContentError, CompanionAINotConfigured, ValueError) as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        log_error(exc, context='个人成长伴侣自由对话失败', user_id=user_id)
        return jsonify({'success': False, 'error': '伴侣暂时无法回应，请稍后重试'}), 500
    return jsonify({'success': True, **result})


@companion_bp.route('/api/companion/reviews/<period>/generate', methods=['POST'])
@login_required
def api_companion_review_generate(period):
    user_id = session['user_id']
    if not get_companion_settings(user_id)['enabled']:
        return jsonify({'success': False, 'error': '请先在伴侣设置中开启功能'}), 400
    if not _ai_configured(user_id):
        return jsonify({'success': False, 'error': '请先配置对话模型'}), 400
    try:
        validate_companion_period(period)
        review, requested = request_monthly_review(user_id, period)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({'success': True, 'requested': requested, 'review': review}), 202


@companion_bp.route('/api/companion/reviews/<period>')
@login_required
def api_companion_review_status(period):
    user_id = session['user_id']
    if not get_companion_settings(user_id)['enabled']:
        return jsonify({'success': False, 'error': '请先在伴侣设置中开启功能'}), 400
    try:
        validate_companion_period(period)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    review = get_companion_review(user_id, period)
    if not review:
        return jsonify({'success': True, 'review': None})
    return jsonify({
        'success': True,
        'review': {
            'period': review['period'],
            'status': review['status'],
            'source_count': review['source_count'],
            'error': review['error'],
        },
    })
