"""个人伴侣的全屏对话、后台管理配置与私密 API。"""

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
    get_companion_decision,
)
from backend.services.companion import (
    CompanionContentError,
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
from backend.services.companion_profile import profile_payload, request_profile_update
from backend.services.companion_decision import (
    CompanionReviewError,
    create_decision_card,
    list_decision_cards,
    update_decision_card,
    review_decision_card,
    remove_decision_card,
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
    return render_template(
        'companion.html',
        settings=settings,
        selected_post=selected_post,
        profile=profile_payload(user_id),
        ai_configured=_ai_configured(user_id),
    )


@companion_bp.route('/admin/companion')
@login_required
def companion_admin_page():
    """管理后台中的伴侣配置、原始线索纠正与理解维护。"""
    user_id = session['user_id']
    return render_template(
        'admin/companion.html',
        settings=get_companion_settings(user_id),
        profile=profile_payload(user_id),
        memories=list_companion_memories(user_id),
        memory_events=list_companion_memory_events(user_id),
        reviews=[_review_for_page(item) for item in list_companion_reviews(user_id)],
        current_period=current_companion_period(),
        ai_configured=_ai_configured(user_id),
    )


@companion_bp.route('/api/companion/settings', methods=['POST'])
@login_required
def api_companion_settings():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    current = get_companion_settings(session['user_id'])
    settings = update_companion_settings(
        session['user_id'],
        enabled=bool(data.get('enabled', current['enabled'])),
        include_private=bool(data.get('include_private', current['include_private'])),
        include_unpublished=bool(data.get('include_unpublished', current['include_unpublished'])),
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
    try:
        _profile, profile_requested = request_profile_update(user_id)
    except CompanionContentError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({
        'success': True,
        **result,
        'profile_requested': profile_requested,
    }), 202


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
    data = request.get_json(silent=True) or {}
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


@companion_bp.route('/api/companion/conversation', methods=['GET'])
@login_required
def api_companion_conversation():
    post_id = request.args.get('post_id', type=int)
    limit = request.args.get('limit', default=100, type=int)
    if not post_id:
        return jsonify({'success': False, 'error': '缺少记录 ID'}), 400
    try:
        post = get_companion_post(session['user_id'], post_id)
        payload = conversation_payload(session['user_id'], post_id, limit=limit or 100)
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
    data = request.get_json(silent=True) or {}
    post_id = data.get('post_id') if isinstance(data, dict) else None
    if isinstance(post_id, bool) or not isinstance(post_id, int) or post_id <= 0:
        return jsonify({'success': False, 'error': '无效的记录 ID'}), 400
    try:
        result = chat_about_post(
            session['user_id'],
            post_id,
            message=data.get('message') or '',
            mode=data.get('mode') or 'understand',
        )
    except (CompanionContentError, CompanionAINotConfigured, ValueError) as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        log_error(exc, context='个人伴侣文章对话失败', user_id=session['user_id'])
        return jsonify({'success': False, 'error': '伴侣暂时无法回应，请稍后重试'}), 500
    return jsonify({'success': True, **result})


@companion_bp.route('/api/companion/general-conversation', methods=['GET'])
@login_required
def api_companion_general_conversation():
    user_id = session['user_id']
    if not get_companion_settings(user_id)['enabled']:
        return jsonify({'success': False, 'error': '伴侣还没有开启', 'disabled': True}), 400
    limit = request.args.get('limit', default=100, type=int)
    return jsonify({
        'success': True,
        **general_conversation_payload(user_id, limit=limit or 100),
    })


@companion_bp.route('/api/companion/general-conversation', methods=['POST'])
@login_required
def api_companion_general_chat():
    user_id = session['user_id']
    if not get_companion_settings(user_id)['enabled']:
        return jsonify({'success': False, 'error': '请先在伴侣设置中开启功能'}), 400

    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    try:
        result = chat_general(
            user_id,
            message=data.get('message') or '',
            mode=data.get('mode') or 'understand',
            compact=bool(data.get('compact')),
        )
    except (CompanionContentError, CompanionAINotConfigured, ValueError) as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        log_error(exc, context='个人伴侣连续对话失败', user_id=user_id)
        return jsonify({'success': False, 'error': '伴侣暂时无法回应，请稍后重试'}), 500
    return jsonify({'success': True, **result})


@companion_bp.route('/api/companion/profile', methods=['GET'])
@login_required
def api_companion_profile_get():
    return jsonify({'success': True, 'profile': profile_payload(session['user_id'])})


@companion_bp.route('/api/companion/profile/generate', methods=['POST'])
@login_required
def api_companion_profile_generate():
    user_id = session['user_id']
    if not _ai_configured(user_id):
        return jsonify({'success': False, 'error': '请先在 AI 设置中配置对话模型'}), 400
    try:
        profile, requested = request_profile_update(user_id)
    except CompanionContentError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({'success': True, 'requested': requested, 'profile': profile}), 202


@companion_bp.route('/api/companion/decisions', methods=['GET'])
@login_required
def api_companion_decisions():
    try:
        cards, due_count = list_decision_cards(
            session['user_id'], status=request.args.get('status') or None)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({'success': True, 'decisions': cards, 'due_count': due_count})


@companion_bp.route('/api/companion/decisions', methods=['POST'])
@login_required
def api_companion_decision_create():
    user_id = session['user_id']
    if not get_companion_settings(user_id)['enabled']:
        return jsonify({'success': False, 'error': '请先在伴侣设置中开启功能'}), 400
    if not _ai_configured(user_id):
        return jsonify({'success': False, 'error': '请先在 AI 设置中配置对话模型'}), 400
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    try:
        decision = create_decision_card(user_id, data)
    except (CompanionContentError, CompanionAINotConfigured, ValueError) as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        log_error(exc, context='个人伴侣决策分析失败', user_id=user_id)
        return jsonify({'success': False, 'error': '决策分析暂时失败，请稍后重试'}), 500
    return jsonify({'success': True, 'decision': decision}), 201


@companion_bp.route('/api/companion/decisions/<int:decision_id>', methods=['PATCH'])
@login_required
def api_companion_decision_update(decision_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    try:
        decision = update_decision_card(session['user_id'], decision_id, data)
    except (CompanionContentError, ValueError) as exc:
        status = 404 if '不存在' in str(exc) else 400
        return jsonify({'success': False, 'error': str(exc)}), status
    return jsonify({'success': True, 'decision': decision})


@companion_bp.route('/api/companion/decisions/<int:decision_id>', methods=['DELETE'])
@login_required
def api_companion_decision_delete(decision_id):
    try:
        remove_decision_card(session['user_id'], decision_id)
    except CompanionContentError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 404
    return jsonify({'success': True})


@companion_bp.route('/api/companion/decisions/<int:decision_id>/review', methods=['POST'])
@login_required
def api_companion_decision_review(decision_id):
    user_id = session['user_id']
    if not get_companion_decision(user_id, decision_id):
        return jsonify({'success': False, 'error': '决策卡片不存在'}), 404
    if not get_companion_settings(user_id)['enabled']:
        return jsonify({'success': False, 'error': '请先在伴侣设置中开启功能'}), 400
    if not _ai_configured(user_id):
        return jsonify({'success': False, 'error': '请先在 AI 设置中配置对话模型'}), 400
    data = request.get_json(silent=True) or {}
    outcome = data.get('outcome') if isinstance(data, dict) else None
    try:
        decision = review_decision_card(user_id, decision_id, outcome)
    except (ValueError, CompanionContentError) as exc:
        status = 404 if '不存在' in str(exc) else 400
        return jsonify({'success': False, 'error': str(exc)}), status
    except CompanionReviewError as exc:
        log_error(exc, context='个人伴侣决策结果 AI 回看失败', user_id=user_id)
        cards, _due_count = list_decision_cards(user_id)
        current = next((item for item in cards if item['id'] == decision_id), None)
        return jsonify({
            'success': False,
            'saved': True,
            'error': '你的实际结果已保存，但 AI 回看暂时失败，可以稍后点“重试回看”。',
            'decision': current,
        }), 502
    except Exception as exc:
        log_error(exc, context='个人伴侣决策结果回看失败', user_id=user_id)
        return jsonify({'success': False, 'error': '结果回看暂时失败，请稍后重试'}), 500
    return jsonify({'success': True, 'decision': decision})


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


@companion_bp.route('/api/companion/reviews/<period>', methods=['GET'])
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
