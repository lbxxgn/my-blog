"""个人伴侣的全屏对话、后台管理配置与私密 API。 - living"""

import logging
from flask import jsonify, request, session
from backend.auth_decorators import login_required
from backend.services.companion.living import list_living_context
from backend.services.companion.living import submit_proactive_feedback
from backend.models import (
    list_companion_rules,
    add_companion_rule,
    set_companion_rule_status,
    update_companion_rule_text,
    record_companion_rule_feedback,
    list_companion_misreads,
    set_companion_misread_status,
    list_companion_threads,
    create_companion_thread,
    update_companion_thread,
)

from .blueprint import (
    companion_bp,
)

logger = logging.getLogger(__name__)


@companion_bp.route('/api/companion/living-context', methods=['GET'])
@login_required
def api_companion_living_context():
    return jsonify({'success': True, **list_living_context(session['user_id'])})


@companion_bp.route('/api/companion/threads', methods=['GET'])
@login_required
def api_companion_threads():
    raw_status = request.args.get('status', '')
    statuses = [s.strip() for s in raw_status.split(',') if s.strip()] or None
    return jsonify({
        'success': True,
        'threads': list_companion_threads(session['user_id'], status=statuses, limit=30),
    })


@companion_bp.route('/api/companion/threads', methods=['POST'])
@login_required
def api_companion_thread_create():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    try:
        thread = create_companion_thread(
            session['user_id'], data.get('question') or '',
            hypothesis_ids=data.get('hypothesis_ids'),
            next_follow_up_at=data.get('next_follow_up_at') or '',
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({'success': True, 'thread': thread}), 201


@companion_bp.route('/api/companion/threads/<int:thread_id>', methods=['PATCH'])
@login_required
def api_companion_thread_update(thread_id):
    data = request.get_json(silent=True) or {}
    try:
        thread = update_companion_thread(session['user_id'], thread_id, data)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if not thread:
        return jsonify({'success': False, 'error': '这个长期问题不存在'}), 404
    return jsonify({'success': True, 'thread': thread})


@companion_bp.route('/api/companion/rules', methods=['GET'])
@login_required
def api_companion_rules():
    return jsonify({
        'success': True,
        'rules': list_companion_rules(session['user_id'], status=None, limit=200),
    })


@companion_bp.route('/api/companion/rules', methods=['POST'])
@login_required
def api_companion_rule_create():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    try:
        rule = add_companion_rule(
            session['user_id'], rule=data.get('rule') or '',
            condition=data.get('condition') or '',
            source_type='explicit', status='active',
            evidence_text=data.get('evidence_text') or '',
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({'success': True, 'rule': rule}), 201


@companion_bp.route('/api/companion/rules/<int:rule_id>', methods=['PATCH'])
@login_required
def api_companion_rule_update(rule_id):
    user_id = session['user_id']
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    owned = any(item['id'] == rule_id for item in list_companion_rules(user_id, status=None, limit=500))
    if not owned:
        return jsonify({'success': False, 'error': '这条相处规则不存在'}), 404
    try:
        if data.get('rule') is not None:
            update_companion_rule_text(
                user_id, rule_id, data.get('rule') or '',
                data.get('condition') if 'condition' in data else None)
        if data.get('status') is not None:
            set_companion_rule_status(user_id, rule_id, data.get('status'))
        if data.get('feedback') in ('helpful', 'harmful'):
            record_companion_rule_feedback(user_id, rule_id, helpful=data['feedback'] == 'helpful')
        elif data.get('feedback') is not None:
            raise ValueError('无效的反馈类型')
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    item = next(i for i in list_companion_rules(user_id, status=None, limit=500) if i['id'] == rule_id)
    return jsonify({'success': True, 'rule': item})


@companion_bp.route('/api/companion/misreads', methods=['GET'])
@login_required
def api_companion_misreads():
    return jsonify({
        'success': True,
        'misreads': list_companion_misreads(session['user_id'], active_only=False, limit=100),
    })


@companion_bp.route('/api/companion/misreads/<int:misread_id>', methods=['PATCH'])
@login_required
def api_companion_misread_update(misread_id):
    data = request.get_json(silent=True) or {}
    status = data.get('status') if isinstance(data, dict) else None
    try:
        updated = set_companion_misread_status(session['user_id'], misread_id, status)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if not updated:
        return jsonify({'success': False, 'error': '这条误读笔记不存在'}), 404
    return jsonify({'success': True})


@companion_bp.route('/api/companion/proactive/feedback', methods=['POST'])
@login_required
def api_companion_proactive_feedback():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    try:
        topic, rule = submit_proactive_feedback(
            session['user_id'],
            message_id=data.get('message_id'),
            topic_key=data.get('topic_key'),
            action=data.get('action') or 'less',
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({'success': True, 'topic': topic, 'rule': rule})
