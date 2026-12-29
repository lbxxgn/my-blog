"""个人伴侣的全屏对话、后台管理配置与私密 API。 - understanding"""

import logging
from flask import jsonify, request, session
from backend.models import (
    set_companion_post_excluded,
    add_companion_user_assertion,
    list_companion_user_assertions,
    set_companion_user_assertion_status,
    list_companion_hypotheses,
    get_companion_hypothesis,
    list_companion_profile_versions,
    get_companion_understanding_run,
    update_companion_understanding_run,
    get_companion_understanding_counts,
    force_reinclude_companion_post,
)
from backend.auth_decorators import login_required
from backend.models import (
    get_companion_settings,
)
from backend.services.companion.conversation import CompanionContentError
from backend.services.companion.profile import profile_payload
from backend.services.companion.profile import request_profile_update
from backend.services.companion.understanding import start_backfill_run
from backend.services.companion.understanding import understanding_status_payload
from backend.services.companion.understanding import apply_hypothesis_feedback
from backend.services.companion.living import record_misread_from_correction
from backend.models import (
    add_companion_rule,
)

from .blueprint import (
    companion_bp,
)
from .pages import (
    _ai_configured,
)

logger = logging.getLogger(__name__)


@companion_bp.route('/api/companion/profile', methods=['GET'])
@login_required
def api_companion_profile_get():
    user_id = session['user_id']
    return jsonify({
        'success': True,
        'profile': profile_payload(user_id),
        'versions': list_companion_profile_versions(user_id, limit=6),
    })


@companion_bp.route('/api/companion/profile/generate', methods=['POST'])
@login_required
def api_companion_profile_generate():
    user_id = session['user_id']
    if not _ai_configured(user_id):
        return jsonify({'success': False, 'error': '请先在 AI 设置中配置对话模型'}), 400
    settings = get_companion_settings(user_id)
    if not settings['enabled']:
        return jsonify({'success': False, 'error': '请先在伴侣设置中开启功能'}), 400
    counts = get_companion_understanding_counts(user_id, settings)
    processed_any = sum(
        counts['observation_posts'].get(key, 0) for key in ('done', 'noise'))
    has_personal_material = bool((settings.get('about_user') or '').strip())
    if not has_personal_material:
        from backend.models.companion_memory import list_agent_memories
        has_personal_material = any(
            item.get('category') != 'style'
            for item in list_agent_memories(user_id, status='active', limit=50)
        )
    has_material = (
        processed_any or counts['assertions'] or any(counts['hypotheses'].values())
        or has_personal_material
    )
    if not has_material:
        try:
            run, _requested = start_backfill_run(user_id, days=90)
        except Exception as exc:
            return jsonify({'success': False, 'error': str(exc)}), 400
        return jsonify({
            'success': True, 'started_backfill': True, 'run': run,
            'profile': profile_payload(user_id),
        }), 202
    try:
        profile, requested = request_profile_update(user_id)
    except CompanionContentError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({'success': True, 'requested': requested, 'profile': profile}), 202


@companion_bp.route('/api/companion/understanding/backfill', methods=['POST'])
@login_required
def api_companion_backfill_start():
    user_id = session['user_id']
    data = request.get_json(silent=True) or {}
    try:
        run, requested = start_backfill_run(user_id, days=data.get('days', 90))
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({'success': True, 'requested': requested, 'run': run}), 202


@companion_bp.route('/api/companion/understanding/status', methods=['GET'])
@login_required
def api_companion_understanding_status():
    return jsonify({'success': True, **understanding_status_payload(session['user_id'])})


@companion_bp.route('/api/companion/understanding/cancel', methods=['POST'])
@login_required
def api_companion_backfill_cancel():
    data = request.get_json(silent=True) or {}
    try:
        run_id = int(data.get('run_id'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': '无效的任务 ID'}), 400
    run = get_companion_understanding_run(session['user_id'], run_id)
    if not run:
        return jsonify({'success': False, 'error': '回填任务不存在'}), 404
    if run['status'] in ('pending', 'running'):
        update_companion_understanding_run(run_id, {'status': 'cancelled', 'error': None})
        run = get_companion_understanding_run(session['user_id'], run_id)
    return jsonify({'success': True, 'run': run})


@companion_bp.route('/api/companion/exclusions', methods=['POST'])
@login_required
def api_companion_exclusion_toggle():
    data = request.get_json(silent=True) or {}
    post_id = data.get('post_id') if isinstance(data, dict) else None
    if isinstance(post_id, bool) or not isinstance(post_id, int) or post_id <= 0:
        return jsonify({'success': False, 'error': '无效的记录 ID'}), 400
    excluded = bool(data.get('excluded'))
    if not set_companion_post_excluded(session['user_id'], post_id, excluded):
        return jsonify({'success': False, 'error': '记录不存在或不属于你的日常记录'}), 404
    return jsonify({'success': True, 'post_id': post_id, 'excluded': excluded})


@companion_bp.route('/api/companion/assertions', methods=['GET'])
@login_required
def api_companion_assertions():
    return jsonify({
        'success': True,
        'assertions': list_companion_user_assertions(
            session['user_id'], active_only=False, limit=300),
    })


@companion_bp.route('/api/companion/assertions', methods=['POST'])
@login_required
def api_companion_assertion_create():
    data = request.get_json(silent=True) or {}
    content = data.get('content') if isinstance(data, dict) else None
    kind = data.get('kind', 'statement') if isinstance(data, dict) else 'statement'
    suppressed = data.get('suppressed_content', '') if isinstance(data, dict) else ''
    reason_type = data.get('reason_type', '') if isinstance(data, dict) else ''
    try:
        assertion = add_companion_user_assertion(
            session['user_id'], content=content, kind=kind,
            source='feedback' if suppressed else 'manual',
            reason_type=reason_type, suppressed_content=suppressed)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    misread = None
    rule = None
    if kind == 'correction' and suppressed and content:
        try:
            misread = record_misread_from_correction(
                session['user_id'], content, mistaken_source=suppressed, source_type='bubble')
        except Exception as exc:
            logger.info('气泡纠正写入误读笔记跳过: %s', exc)
    if data.get('also_rule') and content:
        try:
            rule = add_companion_rule(
                session['user_id'], rule=content,
                condition=data.get('condition') or '之后类似的交流情境',
                source_type='explicit', evidence_text=content[:300], status='active', priority=5)
        except ValueError as exc:
            return jsonify({'success': False, 'error': str(exc)}), 400
    try:
        request_profile_update(session['user_id'])
    except Exception:
        pass
    return jsonify({'success': True, 'assertion': assertion, 'misread': misread, 'rule': rule}), 201


@companion_bp.route('/api/companion/assertions/<int:assertion_id>', methods=['PATCH'])
@login_required
def api_companion_assertion_update(assertion_id):
    data = request.get_json(silent=True) or {}
    status = data.get('status') if isinstance(data, dict) else None
    try:
        updated = set_companion_user_assertion_status(session['user_id'], assertion_id, status)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if not updated:
        return jsonify({'success': False, 'error': '这条记录不存在'}), 404
    try:
        request_profile_update(session['user_id'])
    except Exception:
        pass
    return jsonify({'success': True})


@companion_bp.route('/api/companion/hypotheses', methods=['GET'])
@login_required
def api_companion_hypotheses():
    raw_status = request.args.get('status', '')
    statuses = None
    if raw_status:
        allowed = {'candidate', 'supported', 'confirmed', 'contested', 'outdated', 'rejected'}
        requested = [item.strip() for item in raw_status.split(',') if item.strip()]
        if set(requested) - allowed:
            return jsonify({'success': False, 'error': '无效的假设状态'}), 400
        statuses = requested
    items = list_companion_hypotheses(session['user_id'], statuses=statuses, limit=100)
    return jsonify({'success': True, 'hypotheses': items})


@companion_bp.route('/api/companion/hypotheses/<int:hypothesis_id>', methods=['PATCH'])
@login_required
def api_companion_hypothesis_feedback(hypothesis_id):
    if not get_companion_hypothesis(session['user_id'], hypothesis_id):
        return jsonify({'success': False, 'error': '这条理解不存在'}), 404
    data = request.get_json(silent=True) or {}
    try:
        assertion = apply_hypothesis_feedback(
            session['user_id'], hypothesis_id,
            data.get('feedback') if isinstance(data, dict) else None,
            data.get('correction', '') if isinstance(data, dict) else '',
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    item = get_companion_hypothesis(session['user_id'], hypothesis_id)
    return jsonify({'success': True, 'hypothesis': item, 'assertion': assertion})


@companion_bp.route('/api/companion/understanding/posts/<int:post_id>/reinclude', methods=['POST'])
@login_required
def api_companion_noise_reinclude(post_id):
    if not force_reinclude_companion_post(session['user_id'], post_id):
        return jsonify({'success': False, 'error': '记录不存在或不属于你的日常记录'}), 404
    from backend.services.task_queue import enqueue
    enqueue(
        'companion_observe',
        {'user_id': session['user_id'], 'post_id': post_id},
        dedupe_key=f'companion-observe:{session["user_id"]}:{post_id}',
        priority=7,
    )
    return jsonify({'success': True}), 202
