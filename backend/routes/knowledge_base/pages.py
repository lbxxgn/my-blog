"""速记创建入口与历史页面重定向（保留原 endpoint 与 URL）。"""

from . import knowledge_base_bp  # noqa: F401
from flask import request
from flask import jsonify
from flask import session
from flask import redirect
from flask import url_for
from backend.auth_decorators import login_required
from backend.models import create_post
from backend.models import get_category_by_name
from backend.models import create_category
from datetime import datetime
from backend.logger import log_operation
from backend.logger import api_internal_error


@knowledge_base_bp.route('/quick-note', methods=['GET', 'POST'])
@login_required
def quick_note():
    """快速记事页面（已迁移至知识库独立空间，重定向）"""
    if request.method == 'GET':
        return redirect(url_for('knowledge.index'))
    if request.method == 'POST':
        # Handle both form and JSON requests
        try:
            if request.is_json:
                data = request.get_json()
                title = data.get('title', '')
                content = data.get('content', '')
            else:
                title = request.form.get('title', '')
                content = request.form.get('content', '')

            if not content:
                return jsonify({'success': False, 'error': '内容不能为空'}), 400

            # 获取或创建"快速记事"分类
            category = get_category_by_name('快速记事')
            if not category:
                category_id = create_category('快速记事')
            else:
                category_id = category['id']

            # 快速记事默认私密（与统一随记一致），避免随手记一句的内容被直接公开发表到博客首页
            post_id = create_post(
                title=title if title else datetime.now().strftime('%Y-%m-%d %H:%M'),
                content=content,
                type='note',
                is_published=True,
                category_id=category_id,
                author_id=session['user_id'],
                access_level='private',
                content_format='markdown'
            )

            log_operation(session['user_id'], session.get('username', 'Unknown'),
                          '创建快速笔记', f'文章ID: {post_id}')

            if request.is_json:
                return jsonify({
                    'success': True,
                    'post_id': post_id,
                    'access_level': 'private',
                    'message': '笔记已保存（默认私密）'
                })
            else:
                return redirect(url_for('knowledge_base.timeline'))
        except Exception as e:
            import traceback
            traceback.print_exc()  # 打印到控制台
            if request.is_json:
                return api_internal_error(e)
            else:
                return redirect(url_for('knowledge_base.timeline'))


@knowledge_base_bp.route('/timeline')
@login_required
def timeline():
    """时间线页面（已迁移至知识库独立空间，重定向）"""
    return redirect(url_for('knowledge.index'))


@knowledge_base_bp.route('/incubator')
@login_required
def incubator():
    """孵化箱页面（已迁移至知识库独立空间，重定向）"""
    return redirect(url_for('knowledge.index'))
