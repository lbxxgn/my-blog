"""个人伴侣的全屏对话、后台管理配置与私密 API。"""

import logging

from flask import Blueprint, flash, jsonify, render_template, request, session

from backend.models import (
    get_db_context,
    get_all_categories,
    get_all_tags,
    set_companion_post_excluded,
    add_companion_user_assertion,
    list_companion_user_assertions,
    set_companion_user_assertion_status,
    deactivate_memory_assertions,
    ensure_confirmed_memory_assertions,
    list_companion_hypotheses,
    get_companion_hypothesis,
    list_companion_profile_versions,
    get_companion_understanding_run,
    update_companion_understanding_run,
    get_companion_understanding_counts,
    force_reinclude_companion_post,
)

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
from backend.services.companion_memory import (
    submit_message_feedback as submit_agent_message_feedback,
)
from backend.models.companion_memory import (
    list_agent_memories,
    list_agent_memory_logs,
    get_agent_memory,
    add_agent_memory,
    update_agent_memory,
    archive_agent_memory,
    AGENT_MEMORY_CATEGORIES,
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
from backend.services.companion_understanding import (
    start_backfill_run,
    understanding_status_payload,
    apply_hypothesis_feedback,
)
from backend.services.companion_living import (
    list_living_context,
    submit_proactive_feedback,
    record_misread_from_correction,
)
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
        hypotheses=list_companion_hypotheses(
            user_id, statuses=['supported', 'confirmed', 'contested'], limit=30),
        profile_versions=list_companion_profile_versions(user_id, limit=6),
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
        categories=get_all_categories(post_type='blog', only_with_posts=True, space='blog'),
        tags=get_all_tags(post_type='blog'),
        assertions=list_companion_user_assertions(user_id, active_only=False, limit=100),
        hypotheses=list_companion_hypotheses(
            user_id, statuses=['supported', 'confirmed', 'contested'], limit=30),
        profile_versions=list_companion_profile_versions(user_id, limit=6),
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
    for key in ('persona_prompt', 'chat_thinking_level', 'chat_model'):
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
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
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
    return jsonify({'success': True, **result, 'legacy': True}), 202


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
    user_id = session['user_id']
    with get_db_context() as conn:
        old_row = conn.execute(
            'SELECT content FROM companion_memories WHERE id = ? AND user_id = ?',
            (memory_id, user_id),
        ).fetchone()
    try:
        updated = update_companion_memory(user_id, memory_id, status=status, content=content)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if not updated:
        return jsonify({'success': False, 'error': '记忆不存在或没有需要更新的内容'}), 404
    new_content = (content or (old_row['content'] if old_row else '')).strip()
    try:
        if status in ('rejected', 'outdated'):
            deactivate_memory_assertions(user_id, memory_id)
            default_text = (
                '这条旧理解不符合我，请不要再用它描述我。' if status == 'rejected'
                else '这条理解以前可能适用，现在已经变了。'
            )
            add_companion_user_assertion(
                user_id,
                content=(data.get('correction') or default_text),
                kind='correction', source='feedback', memory_id=memory_id,
                reason_type=(data.get('reason_type') or ('changed' if status == 'outdated' else 'wrong')),
                suppressed_content=old_row['content'] if old_row else '',
            )
        elif status == 'confirmed':
            add_companion_user_assertion(
                user_id, content=f'我确认这个理解：{new_content}',
                kind='statement', source='feedback', memory_id=memory_id,
                reason_type='user_confirmed', supersede_previous=True,
            )
            ensure_confirmed_memory_assertions(user_id)
        request_profile_update(user_id)
    except Exception:
        pass
    return jsonify({'success': True})


@companion_bp.route('/api/companion/memories/<int:memory_id>', methods=['DELETE'])
@login_required
def api_companion_memory_delete(memory_id):
    if not delete_companion_memory(session['user_id'], memory_id):
        return jsonify({'success': False, 'error': '记忆不存在'}), 404
    return jsonify({'success': True})


@companion_bp.route('/api/companion/messages/<int:message_id>/feedback', methods=['POST'])
@login_required
def api_companion_message_feedback(message_id):
    user_id = session['user_id']
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    try:
        result = submit_agent_message_feedback(
            user_id, message_id,
            action=data.get('action') or '',
            reason=str(data.get('reason') or ''),
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        log_error(exc, context='个人伴侣消息反馈失败', user_id=user_id)
        return jsonify({'success': False, 'error': '反馈处理失败，请稍后再试'}), 500
    return jsonify({'success': True, **result})


@companion_bp.route('/api/companion/agent-memories', methods=['GET'])
@login_required
def api_companion_agent_memories():
    user_id = session['user_id']
    try:
        active = list_agent_memories(user_id, status='active', limit=200)
        logs = list_agent_memory_logs(user_id, limit=80)
        superseded = list_agent_memories(user_id, status='superseded', limit=30)
    except Exception:
        active, logs, superseded = [], [], []
    from backend.services.companion_dream import get_core_profile
    from backend.models import get_memory_state
    return jsonify({
        'success': True, 'memories': active, 'logs': logs,
        'superseded': superseded, 'core_profile': get_core_profile(user_id),
        'last_dream_at': get_memory_state(user_id, 'last_dream_at', ''),
    })


@companion_bp.route('/api/companion/agent-memories', methods=['POST'])
@login_required
def api_companion_agent_memory_create():
    user_id = session['user_id']
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    content = str(data.get('content') or '').strip()
    category = str(data.get('category') or 'fact').strip()
    if category not in AGENT_MEMORY_CATEGORIES:
        return jsonify({'success': False, 'error': '无效的记忆分类'}), 400
    if not content or len(content) > 300:
        return jsonify({'success': False, 'error': '记忆内容应为 1～300 字'}), 400
    try:
        mem_id, created = add_agent_memory(
            user_id, category=category, content=content,
            pinned=bool(data.get('pinned')), salience=7 if data.get('pinned') else 6,
            source='manual', actor='user', reason='后台手动添加',
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({
        'success': True, 'created': created, 'memory': get_agent_memory(user_id, mem_id),
    }), (201 if created else 200)


@companion_bp.route('/api/companion/agent-memories/<int:memory_id>', methods=['PATCH'])
@login_required
def api_companion_agent_memory_update(memory_id):
    user_id = session['user_id']
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    if 'category' in data and data['category'] not in AGENT_MEMORY_CATEGORIES:
        return jsonify({'success': False, 'error': '无效的记忆分类'}), 400
    try:
        emb, emb_model = None, ''
        if data.get('content'):
            try:
                from backend.services.companion_memory import _embed_memory_text
                emb, emb_model = _embed_memory_text(user_id, str(data['content']))
            except Exception:
                emb, emb_model = None, ''
        updated = update_agent_memory(
            user_id, memory_id,
            embedding=emb, embedding_model=emb_model,
            content=data.get('content') if 'content' in data else None,
            category=data.get('category') if 'category' in data else None,
            pinned=data.get('pinned') if 'pinned' in data else None,
            salience=data.get('salience') if 'salience' in data else None,
            actor='user', reason='后台手动修改',
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if not updated:
        return jsonify({'success': False, 'error': '记忆不存在'}), 404
    return jsonify({'success': True, 'memory': updated})


@companion_bp.route('/api/companion/agent-memories/dream', methods=['POST'])
@login_required
def api_companion_agent_memory_dream():
    """手动立即触发一次 Dreaming 记忆大整理（同步执行，完成后前端立即可见并可撤销）。"""
    from backend.services.companion_dream import run_memory_dream
    user_id = session['user_id']
    result = run_memory_dream(user_id, force=True)
    return jsonify({'success': True, **result})


@companion_bp.route('/api/companion/agent-memories/logs/<int:log_id>/rollback', methods=['POST'])
@login_required
def api_companion_agent_memory_log_rollback(log_id):
    """撤销某一条记忆变更日志（dream_batch 日志会整批回滚）。"""
    from backend.models import rollback_agent_memory_log
    user_id = session['user_id']
    ok = rollback_agent_memory_log(user_id, log_id)
    if not ok:
        return jsonify({'success': False, 'error': '这条记录不支持撤销，或状态已变化'}), 400
    return jsonify({'success': True})


@companion_bp.route('/api/companion/agent-memories/<int:memory_id>', methods=['DELETE'])
@login_required
def api_companion_agent_memory_delete(memory_id):
    user_id = session['user_id']
    if not archive_agent_memory(user_id, memory_id, reason='后台手动忘掉', actor='user'):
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
            blind=bool(data.get('blind')),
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
            blind=bool(data.get('blind')),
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
    if not processed_any and not counts['assertions']:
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
    )
    return jsonify({'success': True}), 202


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
