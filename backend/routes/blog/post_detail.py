"""文章详情、密码校验、评论、沉淀（blog 蓝图子模块）。"""

from flask import render_template, request, redirect, url_for, session, flash, jsonify, abort
from backend.utils.markdown_renderer import render_content
from backend.models import (
    get_post_by_id,
    get_post_tags, get_comments_by_post, create_comment,
    check_post_access, verify_post_password, get_category_tree, precipitate_post_to_knowledge, get_adjacent_posts,
    get_knowledge_doc_by_source_post_id, get_knowledge_doc,
)

from . import blog_bp, logger  # noqa: F401
from backend.services.post_media import get_optimized_image_url, get_optimized_image_url_cached, extract_post_image_urls, extract_post_excerpt, rewrite_post_image_sources, determine_mobile_image_layout, build_post_card_payload, build_post_card_payloads, serialize_post_for_json  # noqa: F401


def _flatten_tree(nodes, depth=0):
    result = []
    for node in nodes or []:
        result.append({'id': node['id'], 'name': node['name'],
                       'indent': '　' * depth + ('└ ' if depth > 0 else '')})
        result.extend(_flatten_tree(node.get('children'), depth + 1))
    return result


@blog_bp.route('/post/<int:post_id>')
def view_post(post_id):
    """查看单篇文章"""
    try:
        from backend.models import publish_due_posts_throttled
        publish_due_posts_throttled()
    except Exception:
        pass
    post = get_post_by_id(post_id)
    if post is None:
        flash('文章不存在', 'error')
        return redirect(url_for('blog.index'))

    viewer_id = session.get('user_id')
    viewer_role = session.get('role')
    is_owner = viewer_id is not None and viewer_id == post.get('author_id')
    can_manage = viewer_role in ('admin', 'editor')

    # 知识库文档统一入口为 /knowledge/doc/<id>
    if post.get('post_type') == 'knowledge':
        if viewer_id is None:
            flash('此内容需要登录后才能查看', 'warning')
            return redirect(url_for('auth.login', next=request.url))
        return redirect(url_for('knowledge.view_doc', doc_id=post_id))

    # 未发布内容只对作者/管理员/编辑可见，其他人一律 404，避免泄露草稿存在性
    if not post.get('is_published') and not (is_owner or can_manage):
        abort(404)

    # 检查访问权限
    session_passwords = session.get('unlocked_posts', {})

    # Debug logging
    logger.info(f"[Post Access] Viewing post {post_id}, access_level: {post.get('access_level')}, user_id: {session.get('user_id')}")
    logger.info(f"[Post Access] Session passwords: {list(session_passwords.keys()) if session_passwords else 'None'}")

    access_check = check_post_access(
        post_id,
        session.get('user_id'),
        session_passwords
    )

    logger.info(f"[Post Access] Access check result: allowed={access_check['allowed']}, reason={access_check.get('reason')}")

    if not access_check['allowed']:
        # 权限不足，显示相应的提示页面
        reason = access_check['reason']

        logger.info(f"[Post Access] Access denied, reason: {reason}")

        if reason == 'password_required':
            # 密码保护文章，显示密码输入页面
            return render_template('post_password.html', post=post)

        elif reason == 'login_required':
            flash('此文章需要登录后才能查看', 'warning')
            return redirect(url_for('auth.login', next=request.url))

        elif reason == 'private':
            flash('此文章为私密文章，无权访问', 'error')
            return redirect(url_for('blog.index'))

        else:
            flash('无权访问此文章', 'error')
            return redirect(url_for('blog.index'))

    # 按声明格式渲染并清洗 HTML 防止 XSS（html 只清洗不解析，markdown 走 markdown2）
    post['content_html'] = render_content(post['content'], post.get('content_format'))
    post['content_html'] = rewrite_post_image_sources(post['content_html'], size='medium')

    # 获取文章标签
    post['tags'] = get_post_tags(post_id)

    # 获取文章评论
    comments = get_comments_by_post(post_id)

    # 生成完整的文章URL用于分享
    post_url = url_for('blog.view_post', post_id=post_id, _external=True)

    # 知识库分类树（用于"沉淀到知识库"弹窗，仅登录用户）
    kb_tree = get_category_tree('knowledge') if session.get('user_id') else None
    kb_tree_flattened = _flatten_tree(kb_tree) if kb_tree else []

    # 与知识库的双向来源关系
    linked_kb_doc = get_knowledge_doc_by_source_post_id(post_id) if kb_tree else None
    source_kb_doc = (get_knowledge_doc(post['source_post_id'])
                     if session.get('user_id') and post.get('source_post_id') else None)

    # 上一篇/下一篇（仅公开博客文章）
    adjacent = get_adjacent_posts(post_id)

    companion_post_excluded = False
    if is_owner and post.get('post_type') != 'knowledge':
        from backend.models import is_companion_post_excluded
        companion_post_excluded = is_companion_post_excluded(viewer_id, post_id)

    note_meta = {}
    if post.get('type') == 'note' and post.get('metadata'):
        import json as _json
        try:
            parsed = _json.loads(post['metadata'])
            if isinstance(parsed, dict):
                note_meta = parsed
        except (ValueError, TypeError):
            note_meta = {}

    back_url = (request.args.get('back') or '').strip()
    from backend.routes.admin.posts import _safe_admin_back
    back_url = _safe_admin_back(back_url, '')
    return render_template('post.html', post=post, note_meta=note_meta, comments=comments, post_url=post_url,
                           kb_tree=kb_tree, kb_tree_flattened=kb_tree_flattened,
                           linked_kb_doc=linked_kb_doc, source_kb_doc=source_kb_doc,
                           adjacent=adjacent, companion_post_excluded=companion_post_excluded,
                           admin_back_url=back_url or _dashboard_return_url(viewer_id, viewer_role, 'blog'))


def _dashboard_return_url(user_id, role, scope):
    """文章详情页「返回管理」链接：复用后台保存的列表筛选条件。"""
    from backend.routes.admin.posts import _dashboard_return_url as _resolve
    return _resolve(user_id, role, scope)

@blog_bp.route('/post/<int:post_id>/precipitate', methods=['POST'])
def precipitate_to_knowledge(post_id):
    """将博客文章沉淀为知识库文档"""
    if not session.get('user_id'):
        return jsonify({'success': False, 'error': '请先登录'}), 401
    from backend.models import get_category_by_id

    # 对象级权限校验：不得沉淀他人未发布/私密/密码文章
    post = get_post_by_id(post_id)
    if not post:
        return jsonify({'success': False, 'error': '文章不存在'}), 404

    user_id = session.get('user_id')
    role = session.get('role')
    if not post.get('is_published') and user_id != post.get('author_id') and role != 'admin':
        return jsonify({'success': False, 'error': '无权访问该文章'}), 403

    access_check = check_post_access(post_id, user_id, session.get('unlocked_posts', {}))
    if not access_check.get('allowed'):
        return jsonify({'success': False, 'error': '无权访问该文章'}), 403

    data = request.get_json(silent=True) or request.form
    category_id_raw = data.get('category_id')
    try:
        category_id = int(category_id_raw)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': '请选择目标目录'}), 400
    category = get_category_by_id(category_id)
    if not category or category.get('space') != 'knowledge':
        return jsonify({'success': False, 'error': '目标目录不存在'}), 400
    doc_id = precipitate_post_to_knowledge(post_id, category_id)
    if doc_id:
        return jsonify({'success': True, 'doc_id': doc_id,
                        'redirect': url_for('knowledge.view_doc', doc_id=doc_id)})
    return jsonify({'success': False, 'error': '文章不存在或沉淀失败'}), 400

@blog_bp.route('/post/<int:post_id>/verify-password', methods=['POST'])
def verify_post_password_route(post_id):
    """验证密码保护文章的密码"""
    data = request.get_json()
    password = data.get('password', '')

    logger.info(f"[Password Verify] Attempting to verify password for post {post_id}")

    if not password:
        return jsonify({'success': False, 'message': '请输入密码'}), 400

    if verify_post_password(post_id, password):
        # 密码正确，保存到 session
        if 'unlocked_posts' not in session:
            session['unlocked_posts'] = {}

        session['unlocked_posts'][str(post_id)] = True
        session.modified = True

        logger.info(f"[Password Verify] Password verified successfully for post {post_id}")
        logger.info(f"[Password Verify] Session unlocked_posts: {list(session['unlocked_posts'].keys())}")

        return jsonify({
            'success': True,
            'message': '密码验证成功',
            'redirect': url_for('blog.view_post', post_id=post_id)
        })
    else:
        logger.warning(f"[Password Verify] Invalid password for post {post_id}")
        return jsonify({'success': False, 'message': '密码错误，请重试'}), 401

@blog_bp.route('/post/<int:post_id>/comment', methods=['POST'])
def add_comment(post_id):
    """添加评论"""
    post = get_post_by_id(post_id)
    if post is None:
        flash('文章不存在', 'error')
        return redirect(url_for('blog.index'))

    # 禁止向未发布/无权访问的文章写入评论
    if not post.get('is_published'):
        return jsonify({'success': False, 'error': '文章不存在'}), 404
    access_check = check_post_access(post_id, session.get('user_id'), session.get('unlocked_posts', {}))
    if not access_check.get('allowed'):
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'error': '无权评论此文章'}), 403
        flash('无权评论此文章', 'error')
        return redirect(url_for('blog.view_post', post_id=post_id))

    author_name = request.form.get('author_name', '').strip()
    author_email = request.form.get('author_email', '').strip()
    content = request.form.get('content', '').strip()

    # 登录用户不再要求手填姓名：表单已隐藏身份字段，这里回落到会话身份
    if not author_name and session.get('user_id'):
        author_name = (session.get('display_name') or session.get('username') or '').strip()

    # AJAX 提交返回 JSON，前端失败时保留已输入内容
    is_xhr = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    def comment_error(message, status=400):
        if is_xhr:
            return jsonify({'success': False, 'error': message}), status
        flash(message, 'error')
        return redirect(url_for('blog.view_post', post_id=post_id))

    if not author_name or not content:
        return comment_error('姓名和评论内容不能为空')

    if len(author_name) > 50:
        return comment_error('姓名过长')

    if len(content) > 1000:
        return comment_error('评论内容过长')

    # 评论提交后直接展示；管理员仍可在后台隐藏/删除
    create_comment(post_id, author_name, author_email, content)
    if is_xhr:
        return jsonify({'success': True, 'message': '评论提交成功'})
    flash('评论提交成功', 'success')
    return redirect(url_for('blog.view_post', post_id=post_id))
