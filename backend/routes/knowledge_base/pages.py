"""日常随记兼容创建入口与历史页面重定向（保留原 endpoint 与 URL）。"""

from . import knowledge_base_bp  # noqa: F401
from flask import request, jsonify, session, redirect, url_for
from backend.auth_decorators import login_required
from backend.logger import log_operation, api_internal_error


@knowledge_base_bp.route('/quick-note', methods=['GET', 'POST'])
@login_required
def quick_note():
    """历史快速记事入口：统一创建日常随记（posts(type='note')，默认私密）。"""
    if request.method == 'GET':
        return redirect(url_for('agent.agent_page'))
    try:
        data = (request.get_json(silent=True) or {}) if request.is_json else request.form
        title = str(data.get('title') or '').strip()
        content = str(data.get('content') or '').strip()
        local_date = data.get('local_date') or None

        if not content:
            return jsonify({'success': False, 'error': '内容不能为空'}), 400

        from backend.services.agent.notes import create_quick_note
        post_id, _ = create_quick_note(
            session['user_id'],
            content,
            access_level='private',
            title=title or None,
            title_rule='paragraph',
            local_date=local_date,
            source='quick_note',
            is_published=True,
        )

        log_operation(session['user_id'], session.get('username', 'Unknown'),
                      '创建日常随记', f'随记ID: {post_id}')

        if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({
                'success': True,
                'post_id': post_id,
                'access_level': 'private',
                'type': 'note',
                'content_kind': 'note',
                'url': f'/post/{post_id}',
                'message': '已记入日常随记（默认私密）',
            })

        return redirect(url_for('agent.agent_page'))
    except Exception as e:
        if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return api_internal_error(e)
        return redirect(url_for('agent.agent_page'))


@knowledge_base_bp.route('/timeline')
@login_required
def timeline():
    """历史时间线路径：重定向到知识库首页。"""
    return redirect(url_for('knowledge.index'))


@knowledge_base_bp.route('/incubator')
@login_required
def incubator():
    """历史孵化箱路径（孵化卡片已废弃）：重定向到知识库首页。"""
    return redirect(url_for('knowledge.index'))
