"""文章管理与仪表盘（admin 蓝图子模块）。"""

from flask import render_template, request, redirect, url_for, session, flash, jsonify, make_response

from backend.models import (
    get_all_posts, get_all_post_ids, get_post_by_id, create_post, update_post, get_all_categories, set_post_tags, get_db_context, get_all_users, get_all_tags,
    get_post_revisions, get_post_revision, restore_post_revision,
    soft_delete_post, get_deleted_posts, restore_deleted_post, purge_deleted_post,
)
from backend.auth_decorators import login_required, can_edit_post, can_delete_post, role_required, get_current_user
from backend.logger import log_operation, api_internal_error
from backend.utils.markdown_renderer import render_content, render_markdown
import os
import re
from datetime import datetime

from backend.utils.admin_return import admin_list_return_url, safe_admin_back
from backend.utils.timezone import local_to_utc


from . import admin_bp, logger, _auto_title  # noqa: F401


def _normalize_content_format(value):
    """把表单/接口传入的内容格式归一为 'html' 或 'markdown'。"""
    return 'markdown' if str(value or '').strip().lower() == 'markdown' else 'html'


def _parse_tag_names(raw):
    """标签支持中英文逗号，并去重。"""
    names = []
    for name in re.split(r'[,，]', raw or ''):
        name = name.strip()
        if name and name not in names:
            names.append(name)
    return names


def _normalize_publish_at(value):
    """把 datetime-local 的本地时间转为 UTC 存储；无效值返回 None。

    数据库时间统一为 naive UTC（见 backend/utils/timezone.py），
    而 datetime-local 输入的是用户本地（UTC+8）时间，必须换算后再与
    CURRENT_TIMESTAMP 比较，否则会晚 8 小时触发。
    """
    raw = str(value or '').strip()
    if not raw:
        return None
    for fmt in ('%Y-%m-%dT%H:%M', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S'):
        try:
            local_dt = datetime.strptime(raw, fmt)
            return local_to_utc(local_dt).strftime('%Y-%m-%d %H:%M:%S')
        except ValueError:
            continue
    return None


@admin_bp.route('/preview', methods=['POST'])
@login_required
def preview_content():
    """把编辑器内容渲染为与文章详情页一致的安全 HTML，用于实时预览。"""
    try:
        data = request.get_json(silent=True) or {}
        html = render_content(data.get('content', ''), data.get('content_format'))
        return jsonify({'success': True, 'html': html})
    except Exception as e:
        return api_internal_error(e)


@admin_bp.route('/preview-blocks', methods=['POST'])
@login_required
def preview_blocks():
    """把正文按源文块渲染为安全 HTML，供可视化拖拽图片时精确回映射源文位置。"""
    try:
        from backend.utils.source_blocks import render_source_blocks
        data = request.get_json(silent=True) or {}
        content = str(data.get('content') or '')[:300000]
        fmt = _normalize_content_format(data.get('content_format'))
        blocks = render_source_blocks(content, fmt)
        return jsonify({
            'success': True,
            'blocks': blocks,
            'html': ''.join(b['html'] for b in blocks),
        })
    except Exception as e:
        return api_internal_error(e)


@admin_bp.route('/move-image', methods=['POST'])
@login_required
def move_preview_image():
    """纯源文变换：把指定图片移到目标块前/后（不直接落库，作者保存/自动保存才生效）。"""
    from backend.utils.source_blocks import move_image_in_source, render_source_blocks

    data = request.get_json(silent=True) or {}
    content = str(data.get('content') or '')[:300000]
    fmt = _normalize_content_format(data.get('content_format'))
    try:
        new_content = move_image_in_source(
            content,
            data.get('block_index'), data.get('image_index'),
            data.get('target_index'), str(data.get('position') or ''),
            content_format=fmt,
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({
        'success': True,
        'content': new_content,
        'blocks': render_source_blocks(new_content, fmt),
    })


@admin_bp.route('/auto-arrange-images', methods=['POST'])
@login_required
def auto_arrange_images():
    """按正文里的「配图建议」顺序一键把图片摆到对应位置并清除提示（纯代码变换，不落库）。"""
    from backend.models.knowledge import html_to_markdown
    from backend.utils.source_blocks import auto_arrange_images_by_hints

    data = request.get_json(silent=True) or {}
    content = str(data.get('content') or '')[:300000]
    fmt = _normalize_content_format(data.get('content_format'))
    html_out, placed = auto_arrange_images_by_hints(content, fmt)
    out_content = html_to_markdown(html_out).strip() if fmt == 'markdown' else html_out
    return jsonify({
        'success': True,
        'content': out_content,
        'placed_count': placed,
        'content_format': fmt,
    })


@admin_bp.route('/convert-format', methods=['POST'])
@login_required
def convert_content_format():
    """在 HTML 与 Markdown 之间转换正文，切换格式时避免内容丢失。"""
    try:
        data = request.get_json(silent=True) or {}
        content = data.get('content', '')
        target = _normalize_content_format(data.get('to'))
        if target == 'markdown':
            from backend.models.knowledge import html_to_markdown
            converted = html_to_markdown(content)
        else:
            converted = render_markdown(content)
        return jsonify({'success': True, 'content': converted, 'content_format': target})
    except Exception as e:
        return api_internal_error(e)


@admin_bp.route('/image-status/<int:optimization_id>')
@login_required
def image_optimization_status(optimization_id):
    """查询图片优化状态"""
    try:
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT status, thumbnail_path, medium_path, large_path, feed_path,
                       original_size, optimized_size
                FROM optimized_images
                WHERE id = ?
            ''', (optimization_id,))
            result = cursor.fetchone()

        if not result:
            return jsonify({'success': False, 'error': '未找到优化记录'}), 404

        compression_ratio = 0
        if result['original_size'] and result['optimized_size']:
            compression_ratio = (1 - result['optimized_size'] / result['original_size']) * 100

        # 转换存储路径（相对项目根目录或历史绝对路径）为 /static URL
        from backend.utils.media_paths import storage_path_to_url

        def path_to_url(path):
            if not path:
                return None
            url = storage_path_to_url(path)
            if url:
                return url
            # 兜底：无法识别时按文件名拼到 static 下
            return url_for('static', filename=f'uploads/optimized/{os.path.basename(str(path))}')

        return jsonify({
            'success': True,
            'status': result['status'],
            'sizes': {
                'thumbnail': path_to_url(result['thumbnail_path']),
                'medium': path_to_url(result['medium_path']),
                'large': path_to_url(result['large_path']),
                'feed': path_to_url(result['feed_path']) if 'feed_path' in result.keys() else None,
            } if result['status'] == 'completed' else None,
            'compression_ratio': compression_ratio
        })
    except Exception as e:
        logger.error(f'Error fetching optimization status: {e}')
        return api_internal_error(e)

@admin_bp.route('/', strict_slashes=False)
@login_required
def admin_dashboard():
    """管理仪表板 - 列出所有文章包括草稿"""
    try:
        from backend.models import publish_due_posts_throttled
        publish_due_posts_throttled()
    except Exception:
        pass
    page = request.args.get('page', 1, type=int)
    if page < 1:
        page = 1
    per_page = request.args.get('per_page', 20, type=int)
    # 表单中未选择的筛选项会以空字符串提交，必须归一为 None，
    # 否则会被当作 category_id='' / type='' 去查询，导致列表恒为空。
    category_id = request.args.get('category_id') or None
    type_filter = request.args.get('type') or None
    query = (request.args.get('q') or '').strip()
    status_filter = request.args.get('status') or ''
    access_filter = request.args.get('access_level') or ''
    author_filter = request.args.get('author_id', type=int)
    list_scope = (request.args.get('scope') or '').strip()

    return_key = f"admin_list_return:{session.get('user_id')}:{session.get('role')}"

    # 显式「重置」：清空记住的筛选，回到默认列表
    if request.args.get('reset'):
        session.pop(return_key, None)
        return redirect(url_for('admin.admin_dashboard'))

    # 带筛选参数的 URL 始终优先；只有「裸 /admin」（如从详情页返回、点侧栏文章）才复用上次筛选
    if not request.query_string:
        saved = session.get(return_key)
        if (isinstance(saved, str) and saved.startswith('/admin') and not saved.startswith('//')
                and '?' in saved and '\\' not in saved and '\r' not in saved and '\n' not in saved):
            return redirect(saved)

    is_manager = session.get('role') in ('admin', 'editor')
    if not is_manager:
        author_filter = session.get('user_id')

    # 验证 per_page
    if per_page not in [10, 20, 40, 80]:
        per_page = 20

    def _load_posts(target_page):
        return get_all_posts(
            include_drafts=True, page=target_page, per_page=per_page,
            category_id=category_id, type=type_filter, post_type='blog',
            q=query or None, status=status_filter or None,
            access_level=access_filter or None, author_id=author_filter,
            viewer_user_id=session.get('user_id'), viewer_role=session.get('role'),
        )

    posts_data = _load_posts(page)
    # 翻页越界（如手动改 URL）时回到最后一页，避免看到“假空列表”
    if posts_data['total'] > 0 and page > posts_data['total_pages']:
        page = posts_data['total_pages']
        posts_data = _load_posts(page)

    categories = get_all_categories(post_type='blog', space='blog')
    authors = get_all_users() if is_manager else []

    # 计算分页信息
    start_item = (posts_data['page'] - 1) * posts_data['per_page'] + 1
    end_item = min(posts_data['page'] * posts_data['per_page'], posts_data['total'])

    # 计算显示的页码范围
    page_start = max(1, posts_data['page'] - 2)
    page_end = min(posts_data['total_pages'] + 1, posts_data['page'] + 3)
    page_range = list(range(page_start, page_end))
    show_ellipsis = posts_data['total_pages'] > posts_data['page'] + 2

    # 记住当前列表视图（含筛选与分页），从文章详情/编辑页返回时可直接还原；
    # scope=trash 时指向回收站，不覆盖文章管理列表的筛选状态。
    current_list_url = request.full_path.rstrip('?')
    if request.query_string and list_scope != 'trash':
        session[return_key] = current_list_url

    admin_back_url = current_list_url
    return render_template('admin/dashboard.html',
                         posts=posts_data['posts'],
                         categories=categories,
                         pagination=posts_data,
                         start_item=start_item,
                         end_item=end_item,
                         page_range=page_range,
                         show_ellipsis=show_ellipsis,
                         current_category_id=category_id,
                         current_type=type_filter,
                         current_query=query,
                         current_status=status_filter,
                         current_access=access_filter,
                         current_author_id=author_filter,
                         authors=authors,
                         list_scope=list_scope,
                         admin_back_url=admin_back_url)


@admin_bp.route('/post-ids')
@login_required
def dashboard_post_ids():
    """返回当前筛选条件下的全部文章 ID，供后台“全选筛选结果”。"""
    category_id = request.args.get('category_id') or None
    type_filter = request.args.get('type') or None
    query = (request.args.get('q') or '').strip()
    status_filter = request.args.get('status') or ''
    access_filter = request.args.get('access_level') or ''
    author_filter = request.args.get('author_id', type=int)

    if session.get('role') not in ('admin', 'editor'):
        author_filter = session.get('user_id')

    ids = get_all_post_ids(
        include_drafts=True, category_id=category_id, type=type_filter, post_type='blog',
        q=query or None, status=status_filter or None,
        access_level=access_filter or None, author_id=author_filter,
    )
    return jsonify({'success': True, 'ids': ids, 'total': len(ids)})


@admin_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new_post():
    """新建内容（文章 type='post' 或 日常随记 type='note'，随记默认私密）"""
    if request.method == 'POST':
        is_json = request.is_json
        data = (request.get_json(silent=True) or {}) if is_json else request.form

        def _field(name, default=None):
            return data.get(name, default)

        raw_title = str(_field('title', '') or '').strip()
        title = raw_title
        content = _field('content')
        content_format = _normalize_content_format(_field('content_format'))
        note_type = _field('type', 'post')
        if note_type not in ('post', 'note'):
            note_type = 'post'

        if is_json:
            is_published = bool(_field('is_published', False)) and str(_field('is_published')) not in ('0', 'false', 'False')
        else:
            raw_pub = _field('is_published')
            is_published = raw_pub is not None and raw_pub not in ('0', '', 'false', 'False', False)

        category_id = _field('category_id')
        if category_id in ('', None):
            category_id = None
        else:
            category_id = int(category_id)

        default_access = 'private' if note_type == 'note' else 'public'
        access_level = _field('access_level') or default_access
        if note_type == 'note' and access_level not in ('public', 'login', 'private'):
            access_level = default_access
        access_password = (_field('access_password') or '').strip() if access_level == 'password' else None

        publish_at = _normalize_publish_at(_field('publish_at'))
        if publish_at:
            is_published = False

        def _error_response(message):
            if is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'success': False, 'message': message, 'error': message}), 400
            flash(message, 'error')
            categories = get_all_categories(post_type='blog', space='blog')
            all_tags = get_all_tags(post_type='blog')
            return render_template('admin/editor.html',
                post={
                    'title': title or '', 'content': content or '',
                    'content_format': content_format, 'is_published': is_published,
                    'category_id': category_id, 'access_level': access_level,
                    'access_password': access_password,
                },
                categories=categories, all_tags=all_tags)

        if access_level == 'password' and not access_password:
            return _error_response('密码保护文章必须设置非空密码')
        if not content or not str(content).strip():
            return _error_response('内容不能为空')

        if not title:
            if note_type == 'note':
                from backend.services.note_title import build_quick_note_title
                title, _locked = build_quick_note_title(
                    '', content,
                    image_count=str(content).lower().count('<img'),
                    local_date=_field('local_date') or None,
                    title_rule='paragraph',
                )
            else:
                title = _auto_title(content)

        author_id = session.get('user_id')
        post_id = create_post(
            title, content, is_published, category_id, author_id, access_level, access_password,
            type=note_type, content_format=content_format,
        )
        if post_id and publish_at:
            with get_db_context() as conn:
                conn.execute('UPDATE posts SET publish_at = ? WHERE id = ?', (publish_at, post_id))
                conn.commit()

        # 只有普通文章空标题时才异步 AI 生成标题；日常随记永不触发 AI 改标题
        if not raw_title and post_id and note_type != 'note':
            from backend.services.task_queue import enqueue
            enqueue('ai_title', {
                'post_id': post_id,
                'content': content[:3000],
                'user_id': author_id,
            }, dedupe_key=f'ai_title:{post_id}', priority=8)

        # 关联预先生成的 AI 标签历史
        try:
            with get_db_context() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE ai_tag_history
                    SET post_id = ?
                    WHERE id = (
                        SELECT id FROM ai_tag_history
                        WHERE user_id = ? AND post_id IS NULL
                        ORDER BY created_at DESC LIMIT 1
                    )
                """, (post_id, author_id))
                conn.commit()
        except Exception as e:
            logger.warning(f'[AI History] 关联失败: {e}')

        tag_names = _parse_tag_names(_field('tags', '')) if not isinstance(_field('tags'), list) else [str(t).strip() for t in _field('tags') if str(t).strip()]
        if tag_names and tag_names[0]:
            set_post_tags(post_id, tag_names)
        if note_type == 'note' and post_id:
            from backend.services.agent.notes import set_post_metadata
            set_post_metadata(post_id, {
                'kind': _field('kind') or 'moment',
                'mood': _field('mood') or '',
                'source': _field('source') or 'quick_note',
                'title_locked': bool(raw_title),
            })

        if is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({
                'success': True,
                'post_id': post_id,
                'is_published': is_published,
                'type': note_type,
                'content_kind': 'note' if note_type == 'note' else 'article',
                'access_level': access_level,
                'redirect': url_for('blog.view_post', post_id=post_id)
            })
        if note_type == 'note':
            flash('日常随记已记下' if is_published else '随记草稿已保存', 'success')
            return redirect(url_for('blog.view_post', post_id=post_id))
        flash('文章发布成功' if is_published else '草稿保存成功', 'success')
        return redirect(url_for('blog.view_post', post_id=post_id))

    back_to_admin = safe_admin_back(request.args.get('back'), None) or admin_list_return_url(session.get('user_id'), session.get('role'), 'blog')
    categories = get_all_categories(post_type='blog', space='blog')
    all_tags = get_all_tags(post_type='blog')
    response = make_response(render_template('admin/editor.html', post=None, categories=categories, all_tags=all_tags,
                                             back_to_admin=back_to_admin))
    response.headers.setdefault('Cache-Control', 'no-store')
    return response


@admin_bp.route('/edit/<int:post_id>', methods=['GET', 'POST'])
@can_edit_post
def edit_post(post_id):
    """编辑现有文章"""
    post = get_post_by_id(post_id)
    if post is None:
        flash('文章不存在', 'error')
        return redirect(url_for('admin.admin_dashboard'))

    if request.method == 'POST':
        raw_title = (request.form.get('title') or '').strip()
        title = raw_title
        content = request.form.get('content')
        content_format = _normalize_content_format(request.form.get('content_format'))
        # 如果文章已经发布，保持发布状态；否则根据表单决定
        if post['is_published']:
            is_published = True
        else:
            is_published = request.form.get('is_published') is not None
        category_id = request.form.get('category_id')
        if category_id == '':
            category_id = None
        elif category_id is not None:
            category_id = int(category_id)

        # 访问权限设置：留空表示沿用原密码；首次切换为密码保护必须填写
        access_level = request.form.get('access_level', 'public')
        submitted_password = (request.form.get('access_password') or '').strip()
        publish_at = _normalize_publish_at(request.form.get('publish_at'))
        if post['is_published']:
            # 已发布文章保持发布状态：忽略编辑页里残留/误填的定时发布时间，
            # 避免一次普通保存就把文章静默下线并转入定时发布。
            if publish_at:
                flash('文章已发布，已忽略填写的定时发布时间；如需定时发布请先取消发布', 'warning')
            publish_at = None
        elif publish_at:
            is_published = False

        if access_level == 'password':
            access_password = submitted_password or post.get('access_password')
            if not access_password:
                flash('密码保护文章必须设置非空密码', 'error')
                if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                    return jsonify({'success': False, 'error': '密码保护文章必须设置非空密码'}), 400
                categories = get_all_categories(post_type='blog', space='blog')
                all_tags = get_all_tags(post_type='blog')
                post['access_password'] = ''
                return render_template('admin/editor.html', post=post, categories=categories, all_tags=all_tags)
        else:
            access_password = None

        if not content:
            flash('内容不能为空', 'error')
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'success': False, 'error': '内容不能为空'}), 400
            categories = get_all_categories(post_type='blog', space='blog')
            all_tags = get_all_tags(post_type='blog')
            # 保留用户已输入的数据，避免清空
            post['title'] = title or ''
            post['content'] = content or ''
            post['content_format'] = content_format
            post['category_id'] = category_id
            post['access_level'] = access_level
            post['access_password'] = access_password
            return render_template('admin/editor.html', post=post, categories=categories, all_tags=all_tags)

        if not title:
            title = post['title'] if post.get('type') == 'note' and post.get('title') else _auto_title(content)

        # 处理标签
        tag_names = _parse_tag_names(request.form.get('tags', ''))

        # 更新文章
        update_post(post_id, title, content, is_published, category_id, access_level, access_password, content_format=content_format)
        with get_db_context() as conn:
            conn.execute('UPDATE posts SET publish_at = ? WHERE id = ?', (publish_at, post_id))
            conn.commit()

        # 只有普通文章空标题才入队 AI 改标题（日常随记保持自己的标题规则）
        if not raw_title and post.get('type') != 'note':
            from backend.services.task_queue import enqueue
            enqueue('ai_title', {
                'post_id': post_id,
                'content': content[:3000],
                'user_id': session.get('user_id'),
            }, dedupe_key=f'ai_title:{post_id}', priority=8)

        # 更新标签
        if tag_names and tag_names[0]:
            set_post_tags(post_id, tag_names)
        else:
            # 清空所有标签
            with get_db_context() as conn:
                cursor = conn.cursor()
                cursor.execute('DELETE FROM post_tags WHERE post_id = ?', (post_id,))
                conn.commit()

        flash('文章更新成功', 'success')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({
                'success': True,
                'post_id': post_id,
                'is_published': is_published,
                'redirect': url_for('blog.view_post', post_id=post_id)
            })
        return redirect(url_for('blog.view_post', post_id=post_id))

    back_to_admin = safe_admin_back(request.args.get('back'), None) or admin_list_return_url(session.get('user_id'), session.get('role'), 'blog')
    categories = get_all_categories(post_type='blog', space='blog')
    all_tags = get_all_tags(post_type='blog')
    from backend.utils.source_blocks import prepare_blog_for_visual_editor
    display_post, visual_converted = prepare_blog_for_visual_editor(post)
    response = make_response(render_template(
        'admin/editor.html', post=display_post, categories=categories, all_tags=all_tags,
        back_to_admin=back_to_admin, visual_format_note=visual_converted,
    ))
    response.headers.setdefault('Cache-Control', 'no-store')
    return response

@admin_bp.route('/unpublish/<int:post_id>', methods=['POST'])
@can_edit_post
def unpublish_post(post_id):
    """取消发布，回到草稿状态。"""
    with get_db_context() as conn:
        conn.execute('UPDATE posts SET is_published = 0, publish_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?', (post_id,))
        conn.commit()
        flash('已取消发布，文章回到草稿状态', 'success')
        return redirect(url_for('admin.edit_post', post_id=post_id))


@admin_bp.route('/delete/<int:post_id>', methods=['POST'])
@can_delete_post
def delete_post_route(post_id):
    """删除文章"""
    post = get_post_by_id(post_id)
    if post is None:
        if request.headers.get('Content-Type') == 'application/json':
            return jsonify({'success': False, 'error': '文章不存在'}), 404
        flash('文章不存在', 'error')
        return redirect(url_for('admin.admin_dashboard'))

    soft_delete_post(post_id)

    # 如果是 AJAX 请求，返回 JSON
    if request.headers.get('Content-Type') == 'application/json' or \
       request.headers.get('Accept') == 'application/json':
        return jsonify({'success': True, 'message': '文章已移入回收站'})

    flash('文章已移入回收站', 'success')
    return redirect(url_for('admin.admin_dashboard'))

@admin_bp.route('/convert-note/<int:post_id>', methods=['POST'])
@can_edit_post
def convert_note_to_post(post_id):
    """将日常随记转为文章草稿（不直接公开，跳编辑器确认标题与可见性）"""
    post = get_post_by_id(post_id)
    if post is None:
        flash('内容不存在', 'error')
        return redirect(url_for('admin.admin_dashboard'))

    user_id = session.get('user_id')
    username = session.get('username', 'Unknown')

    if post.get('type') != 'note' or post.get('post_type') != 'blog':
        flash('只有日常随记可以转为文章草稿', 'info')
        return redirect(url_for('admin.edit_post', post_id=post_id))

    update_post(post_id, post['title'], post['content'], False,
                post.get('category_id'), post.get('access_level', 'private'),
                post.get('access_password'), type='post')
    with get_db_context() as conn:
        conn.execute('UPDATE posts SET publish_at = NULL WHERE id = ?', (post_id,))
        conn.commit()

    log_operation(user_id, username, '随记转为文章草稿',
                  f'文章ID: {post_id}, 标题: {post["title"]}')

    flash('已转为文章草稿，请确认标题与可见性后再发布', 'success')
    return redirect(url_for('admin.edit_post', post_id=post_id))


@admin_bp.route('/trash')
@role_required('admin')
def trash_list():
    """回收站"""
    posts = get_deleted_posts()
    return render_template('admin/trash.html', posts=posts,
                           back_to_admin=admin_list_return_url(session.get('user_id'), session.get('role'), 'blog'))


@admin_bp.route('/trash/<int:post_id>/restore', methods=['POST'])
@role_required('admin')
def restore_from_trash(post_id):
    if restore_deleted_post(post_id):
        flash('文章已恢复', 'success')
    else:
        flash('文章不存在或未删除', 'error')
    return redirect(url_for('admin.trash_list'))


@admin_bp.route('/trash/<int:post_id>/purge', methods=['POST'])
@role_required('admin')
def purge_from_trash(post_id):
    if purge_deleted_post(post_id):
        flash('文章已永久删除', 'success')
    else:
        flash('文章不存在或未删除', 'error')
    return redirect(url_for('admin.trash_list'))


@admin_bp.route('/revisions/<int:post_id>')
@can_edit_post
def revision_list(post_id):
    post = get_post_by_id(post_id)
    if not post:
        flash('文章不存在', 'error')
        return redirect(url_for('admin.admin_dashboard'))
    revisions = get_post_revisions(post_id)
    return render_template('admin/revisions.html', post=post, revisions=revisions,
                           back_to_admin=admin_list_return_url(session.get('user_id'), session.get('role'), 'blog'))


@admin_bp.route('/revisions/<int:revision_id>/restore', methods=['POST'])
@role_required('admin', 'editor', 'author')
def restore_revision_route(revision_id):
    revision = get_post_revision(revision_id)
    if not revision:
        flash('版本不存在', 'error')
        return redirect(url_for('admin.admin_dashboard'))
    post = get_post_by_id(revision['post_id'])
    if not post:
        flash('文章不存在', 'error')
        return redirect(url_for('admin.admin_dashboard'))
    user = get_current_user()
    if user.get('role') == 'author' and post.get('author_id') != user.get('id'):
        flash('无权恢复此版本', 'error')
        return redirect(url_for('admin.admin_dashboard'))
    if restore_post_revision(revision_id):
        flash('已恢复到该历史版本', 'success')
    else:
        flash('恢复失败', 'error')
    return redirect(url_for('admin.revision_list', post_id=post['id']))
