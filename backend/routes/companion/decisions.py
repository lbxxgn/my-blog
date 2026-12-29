"""个人伴侣的全屏对话、后台管理配置与私密 API。 - decisions"""

import logging
from flask import jsonify, request, session
from backend.auth_decorators import login_required
from backend.logger import log_error
from backend.models import (
    get_companion_settings,
    get_companion_review,
    get_companion_decision,
)
from backend.services.companion.conversation import CompanionContentError
from backend.services.companion.review import request_monthly_review
from backend.services.companion.review import validate_companion_period
from backend.services.companion.decision import CompanionReviewError
from backend.services.companion.decision import create_decision_card
from backend.services.companion.decision import list_decision_cards
from backend.services.companion.decision import update_decision_card
from backend.services.companion.decision import review_decision_card
from backend.services.companion.decision import remove_decision_card
from backend.services.companion.llm import CompanionAINotConfigured

from .blueprint import (
    companion_bp,
)
from .pages import (
    _ai_configured,
)

logger = logging.getLogger(__name__)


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
