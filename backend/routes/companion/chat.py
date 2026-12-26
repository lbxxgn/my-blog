"""个人伴侣的全屏对话、后台管理配置与私密 API。 - chat"""

import logging
from flask import jsonify, request, session
from backend.models import (
    get_db_context,
    add_companion_user_assertion,
    deactivate_memory_assertions,
    ensure_confirmed_memory_assertions,
)
from backend.auth_decorators import login_required
from backend.logger import log_error
from backend.models import (
    get_companion_settings,
    list_companion_memories,
    update_companion_memory,
    delete_companion_memory,
)
from backend.services.companion_memory import (
    classify_memory_category,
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
    conversation_payload,
    chat_about_post,
    general_conversation_payload,
    chat_general,
)
from backend.services.companion_profile import request_profile_update
from backend.ai_services.companion import CompanionAINotConfigured

from .blueprint import (
    companion_bp,
)

logger = logging.getLogger(__name__)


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
    raw_category = str(data.get('category') or '').strip()
    category = raw_category or classify_memory_category(content)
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
