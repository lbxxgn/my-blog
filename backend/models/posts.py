"""
Post Model Functions

文章 CRUD、搜索、分页与访问控制。
"""

import hmac

from werkzeug.security import generate_password_hash, check_password_hash

from .db import get_db_context, _safe_replace_post_fts, _safe_delete_post_fts
from backend.utils.text import make_excerpt
from .revisions import create_post_revision, cleanup_post_relations

__all__ = [
    'create_post',
    'update_post',
    'delete_post',
    'get_all_posts',
    'get_all_post_ids',
    'get_all_posts_cursor',
    'get_post_by_id',
    'get_posts_by_author',
    'get_post_excerpt',
    'check_post_access',
    'verify_post_password',
    'hash_access_password',
    'verify_access_password',
    'search_posts',
    'get_adjacent_posts',
    'post_listing_visibility',
    'sanitize_posts_for_viewer',
    'get_content_kind',
    'get_lifecycle_status',
    'validate_post_category_space',
]

_VALID_BLOG_TYPES = ('post', 'note')


def get_content_kind(row):
    """对外统一内容类型：'article'（文章）/ 'note'（日常随记）/ 'knowledge'（知识库文档）。"""
    if not row:
        return 'article'
    post_type = row.get('post_type') if hasattr(row, 'get') else None
    type_ = row.get('type') if hasattr(row, 'get') else None
    if post_type == 'knowledge':
        return 'knowledge'
    return 'note' if type_ == 'note' else 'article'


def get_lifecycle_status(row):
    """生命周期状态（草稿只是一种状态）：draft / scheduled / published。"""
    if not row:
        return 'draft'
    getter = row.get if hasattr(row, 'get') else lambda k, d=None: None
    if getter('is_published'):
        return 'published'
    return 'scheduled' if getter('publish_at') else 'draft'


def validate_post_category_space(cursor, category_id, post_type):
    """知识库文档只能挂 space='knowledge' 的分类，防止挂到博客分类下在知识库树中消失。"""
    if category_id is None or post_type != 'knowledge':
        return
    cursor.execute('SELECT space FROM categories WHERE id = ?', (category_id,))
    row = cursor.fetchone()
    if row is None:
        raise ValueError(f'分类不存在: {category_id}')
    space = row['space'] or 'blog'
    if space != 'knowledge':
        raise ValueError('知识库文档的分类必须属于知识库空间（space=knowledge）')


_PASSWORD_HASH_PREFIXES = ('scrypt:', 'pbkdf2:')


def hash_access_password(password):
    """访问密码只存哈希；已哈希值保持幂等，兼容历史明文数据。"""
    if not password:
        return password
    if str(password).startswith(_PASSWORD_HASH_PREFIXES):
        return password
    return generate_password_hash(password)


def verify_access_password(stored, provided):
    """校验访问密码，兼容历史明文存量。"""
    if not stored or provided is None:
        return False
    stored = str(stored)
    if stored.startswith(_PASSWORD_HASH_PREFIXES):
        return check_password_hash(stored, str(provided))
    return hmac.compare_digest(stored, str(provided))


def create_post(title, content, is_published=False, category_id=None, author_id=None, access_level='public', access_password=None, type='post', post_type='blog', content_format='html', dedupe=True, source_url=None):
    """
    创建新文章

    Args:
        title (str): 文章标题
        content (str): 文章内容（HTML 或 Markdown）
        is_published (bool): 是否立即发布。默认为False（草稿）
        category_id (int, optional): 分类ID。默认为None
        author_id (int, optional): 作者ID。默认为None
        access_level (str): 访问级别。默认为'public'
        access_password (str, optional): 访问密码。默认为None
        type (str): 文章类型。默认为'post'
        post_type (str): 内容空间。'blog'（博客）或 'knowledge'（知识库）
        content_format (str): 内容格式。'html'（富文本）或 'markdown'

    Returns:
        int: 新创建文章的ID

    Note:
        - 自动更新FTS全文搜索索引
        - 触发器已禁用，手动维护索引
        - 包含60秒内重复内容防重保护
    """
    post_type = post_type or 'blog'
    if post_type not in ('blog', 'knowledge'):
        raise ValueError(f'非法 post_type: {post_type!r}')
    if post_type == 'knowledge':
        type = 'post'
    elif (type or 'post') not in _VALID_BLOG_TYPES:
        raise ValueError(f'非法博客内容 type: {type!r}')
    else:
        type = type or 'post'

    with get_db_context() as conn:
        cursor = conn.cursor()

        validate_post_category_space(cursor, category_id, post_type)

        # 防重保护：同一作者60秒内发布相同标题+内容的文章，返回已有文章ID
        if dedupe and author_id is not None:
            cursor.execute(
                """SELECT id FROM posts
                   WHERE author_id = ? AND title = ? AND content = ?
                     AND created_at > datetime('now', '-60 seconds')
                    ORDER BY created_at DESC LIMIT 1""",
                (author_id, title, content)
            )
            existing = cursor.fetchone()
            if existing:
                return existing['id']

        cursor.execute(
            'INSERT INTO posts (title, content, is_published, category_id, author_id, access_level, access_password, type, post_type, content_format, source_url) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (title, content, is_published, category_id, author_id, access_level, hash_access_password(access_password), type, post_type, content_format or 'html', (source_url or '').strip() or None)
        )
        post_id = cursor.lastrowid

        # 手动更新FTS全文搜索索引（触发器已禁用以避免SQL逻辑错误）
        _safe_replace_post_fts(cursor, post_id, title, content)

        conn.commit()
        _enqueue_post_embedding(post_id, post_type)
        _enqueue_companion_analysis(post_id, author_id)
        return post_id

def update_post(post_id, title, content, is_published, category_id=None, access_level=None, access_password=None, type=None, content_format=None, source_url=None):
    """
    Update an existing post

    Args:
        post_id (int): 文章ID
        title (str): 文章标题
        content (str): 文章内容
        is_published (bool): 是否发布
        category_id (int, optional): 分类ID
        access_level (str, optional): 访问级别
        access_password (str, optional): 访问密码
        type (str, optional): 文章类型
        content_format (str, optional): 内容格式。'html' 或 'markdown'，None 表示不修改
    """
    # 更新前保存历史快照，便于误覆盖后回滚
    try:
        create_post_revision(post_id)
    except Exception:
        pass

    with get_db_context() as conn:
        cursor = conn.cursor()

        # Build update SQL dynamically based on which optional fields are provided
        if access_level is not None and type is not None:
            cursor.execute(
                'UPDATE posts SET title = ?, content = ?, is_published = ?, category_id = ?, access_level = ?, access_password = ?, type = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?',
                (title, content, is_published, category_id, access_level, hash_access_password(access_password), type, post_id)
            )
        elif access_level is not None:
            cursor.execute(
                'UPDATE posts SET title = ?, content = ?, is_published = ?, category_id = ?, access_level = ?, access_password = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?',
                (title, content, is_published, category_id, access_level, hash_access_password(access_password), post_id)
            )
        elif type is not None:
            cursor.execute(
                'UPDATE posts SET title = ?, content = ?, is_published = ?, category_id = ?, type = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?',
                (title, content, is_published, category_id, type, post_id)
            )
        else:
            cursor.execute(
                'UPDATE posts SET title = ?, content = ?, is_published = ?, category_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?',
                (title, content, is_published, category_id, post_id)
            )

        # 内容格式（html/markdown）单独更新，避免打乱上面的可选字段分支
        if content_format is not None:
            cursor.execute(
                'UPDATE posts SET content_format = ? WHERE id = ?',
                (content_format, post_id)
            )

        if source_url is not None:
            cursor.execute(
                'UPDATE posts SET source_url = ? WHERE id = ?',
                (str(source_url).strip() or None, post_id)
            )

        # Manually update FTS (triggers are disabled)
        _safe_replace_post_fts(cursor, post_id, title, content)

        conn.commit()
        _enqueue_post_embedding(post_id)
        _enqueue_companion_analysis(post_id)
        return True

def delete_post(post_id):
    """Delete a post"""
    with get_db_context() as conn:
        cleanup_post_relations(conn, post_id)
        cursor = conn.cursor()
        cursor.execute('DELETE FROM posts WHERE id = ?', (post_id,))

        # Manually delete from FTS (triggers are disabled)
        _safe_delete_post_fts(cursor, post_id)

        conn.commit()
        _remove_post_embedding(post_id)

def _private_visibility_conditions(viewer_user_id=None, viewer_role=None):
    """列表查询的 private 可见性 SQL 条件（未登录仅看非 private；作者/管理员可见）。

    与 sanitize_posts_for_viewer 的隐藏规则保持一致，保证 COUNT 与分页不被
    隐藏的私密文章撑大，避免出现空页。
    """
    if viewer_role == 'admin':
        return None, []
    if viewer_user_id is not None:
        return "(COALESCE(posts.access_level, 'public') != 'private' OR posts.author_id = ?)", [viewer_user_id]
    return "COALESCE(posts.access_level, 'public') != 'private'", []


def get_all_posts(include_drafts=False, page=1, per_page=20, category_id=None, type=None, post_type='blog',
                   q=None, status=None, access_level=None, author_id=None,
                   viewer_user_id=None, viewer_role=None):
    """Get all posts with pagination, optionally including drafts and filtering by category and type"""
    with get_db_context() as conn:
        cursor = conn.cursor()

        # Build WHERE clause
        where_conditions = []
        params = []

        where_conditions.append('posts.deleted_at IS NULL')

        if not include_drafts:
            where_conditions.append('posts.is_published = 1')

        private_cond, private_params = _private_visibility_conditions(viewer_user_id, viewer_role)
        if private_cond:
            where_conditions.append(private_cond)
            params.extend(private_params)

        if category_id == 'none':
            where_conditions.append('posts.category_id IS NULL')
        elif category_id is not None:
            where_conditions.append('posts.category_id = ?')
            params.append(category_id)

        if type is not None:
            where_conditions.append('posts.type = ?')
            params.append(type)

        if post_type is not None:
            where_conditions.append('posts.post_type = ?')
            params.append(post_type)

        if q:
            # 转义 LIKE 通配符，避免用户输入 % 或 _ 时匹配到全部内容
            escaped_q = str(q).replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            where_conditions.append("(posts.title LIKE ? ESCAPE '\\' OR posts.content LIKE ? ESCAPE '\\')")
            like = f'%{escaped_q}%'
            params.extend([like, like])

        if status == 'published':
            where_conditions.append('posts.is_published = 1')
        elif status == 'draft':
            where_conditions.append('posts.is_published = 0 AND posts.publish_at IS NULL')
        elif status == 'scheduled':
            where_conditions.append('posts.is_published = 0 AND posts.publish_at IS NOT NULL')

        if access_level:
            where_conditions.append('posts.access_level = ?')
            params.append(access_level)

        if author_id:
            where_conditions.append('posts.author_id = ?')
            params.append(author_id)

        # 构建安全的WHERE子句 - 仅使用硬编码的条件
        where_clause = ' AND '.join(where_conditions) if where_conditions else '1=1'

        # 验证where_clause只包含安全的条件（防止代码注入）
        allowed_patterns = ['posts.deleted_at IS NULL', 'posts.is_published = ', 'posts.category_id IS NULL', 'posts.category_id = ', 'posts.type = ', 'posts.post_type = ', 'posts.title LIKE ', 'posts.publish_at IS ', 'posts.access_level = ', 'posts.author_id = ', '1=1']
        if not any(allowed in where_clause for allowed in allowed_patterns):
            raise ValueError(f"Invalid WHERE clause: {where_clause}")

        # Count total posts
        count_query = '''
            SELECT COUNT(*) as count
            FROM posts
            LEFT JOIN categories ON posts.category_id = categories.id
            WHERE ''' + where_clause
        cursor.execute(count_query, params)
        total_count = cursor.fetchone()['count']

        # Calculate offset
        offset = (page - 1) * per_page

        # Get posts for current page
        query = '''
            SELECT posts.*,
                   categories.name as category_name,
                   categories.id as category_id,
                   users.id as author_id,
                   users.username as author_username,
                   users.display_name as author_display_name
            FROM posts
            LEFT JOIN categories ON posts.category_id = categories.id
            LEFT JOIN users ON posts.author_id = users.id
            WHERE ''' + where_clause + '''
            ORDER BY posts.created_at DESC
            LIMIT ? OFFSET ?
        '''
        cursor.execute(query, params + [per_page, offset])

        posts = [dict(row) for row in cursor.fetchall()]
        for _p in posts:
            _p['content_kind'] = get_content_kind(_p)

        return {
            'posts': posts,
            'total': total_count,
            'page': page,
            'per_page': per_page,
            'total_pages': (total_count + per_page - 1) // per_page if total_count > 0 else 1
        }

def get_all_post_ids(include_drafts=False, category_id=None, type=None, post_type='blog',
                     q=None, status=None, access_level=None, author_id=None):
    """返回当前筛选条件下的全部文章 ID（用于后台“全选筛选结果”）。"""
    where_conditions = ['posts.deleted_at IS NULL']
    params = []
    if not include_drafts:
        where_conditions.append('posts.is_published = 1')
    if category_id == 'none':
        where_conditions.append('posts.category_id IS NULL')
    elif category_id is not None:
        where_conditions.append('posts.category_id = ?')
        params.append(category_id)
    if type is not None:
        where_conditions.append('posts.type = ?')
        params.append(type)
    if post_type is not None:
        where_conditions.append('posts.post_type = ?')
        params.append(post_type)
    if q:
        escaped_q = str(q).replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        where_conditions.append("(posts.title LIKE ? ESCAPE '\\' OR posts.content LIKE ? ESCAPE '\\')")
        like = f'%{escaped_q}%'
        params.extend([like, like])
    if status == 'published':
        where_conditions.append('posts.is_published = 1')
    elif status == 'draft':
        where_conditions.append('posts.is_published = 0 AND posts.publish_at IS NULL')
    elif status == 'scheduled':
        where_conditions.append('posts.is_published = 0 AND posts.publish_at IS NOT NULL')
    if access_level:
        where_conditions.append('posts.access_level = ?')
        params.append(access_level)
    if author_id:
        where_conditions.append('posts.author_id = ?')
        params.append(author_id)
    where_clause = ' AND '.join(where_conditions)
    with get_db_context() as conn:
        try:
            rows = conn.execute(f'SELECT posts.id FROM posts WHERE {where_clause} ORDER BY posts.created_at DESC', params).fetchall()
            return [row['id'] for row in rows]
        finally:
            pass


def _parse_post_cursor(cursor_value):
    """解析文章游标。

    新格式为 ``"<created_at>|<id>"``（同一秒有多篇文章时按 id 继续翻页）；
    兼容旧版纯 ``created_at`` 时间戳（无法区分同秒，仅按时间小于翻页）。
    """
    if not cursor_value:
        return None, None
    raw = str(cursor_value).strip()
    if '|' in raw:
        time_part, id_part = raw.rsplit('|', 1)
        try:
            return time_part, int(id_part)
        except ValueError:
            return time_part, None
    return raw, None


def get_all_posts_cursor(cursor_time=None, per_page=20, include_drafts=False, category_id=None, post_type='blog',
                         viewer_user_id=None, viewer_role=None):
    """
    Get all posts using cursor-based pagination for better performance

    Args:
        cursor_time: 时间游标；推荐传上一页返回的复合游标（created_at|id），
            兼容旧版纯 created_at 时间戳
        per_page: Number of posts per page
        include_drafts: Whether to include draft posts
        category_id: Filter by category ID
        post_type: Filter by content space ('blog'/'knowledge'/None for all)
        viewer_user_id: 当前查看者 id（用于过滤 private 文章）
        viewer_role: 当前查看者角色（admin 可见全部）

    Returns:
        dict with posts, next_cursor, has_more
    """
    cursor_time, cursor_id = _parse_post_cursor(cursor_time)
    with get_db_context() as conn:
        cursor = conn.cursor()

        # Build WHERE clause
        where_conditions = []
        params = []

        where_conditions.append('posts.deleted_at IS NULL')

        if not include_drafts:
            where_conditions.append('posts.is_published = 1')

        private_cond, private_params = _private_visibility_conditions(viewer_user_id, viewer_role)
        if private_cond:
            where_conditions.append(private_cond)
            params.extend(private_params)

        if category_id == 'none':
            where_conditions.append('posts.category_id IS NULL')
        elif category_id is not None:
            where_conditions.append('posts.category_id = ?')
            params.append(category_id)

        if post_type is not None:
            where_conditions.append('posts.post_type = ?')
            params.append(post_type)

        if cursor_time:
            if cursor_id is not None:
                # 复合游标：同秒文章按 id 继续翻页，避免漏数据
                where_conditions.append(
                    '(posts.created_at < ? OR (posts.created_at = ? AND posts.id < ?))'
                )
                params.extend([cursor_time, cursor_time, cursor_id])
            else:
                where_conditions.append('posts.created_at < ?')
                params.append(cursor_time)

        where_clause = ' AND '.join(where_conditions) if where_conditions else '1=1'

        # Get posts
        query = '''
            SELECT posts.*,
                   categories.name as category_name,
                   categories.id as category_id,
                   users.id as author_id,
                   users.username as author_username,
                   users.display_name as author_display_name
            FROM posts
            LEFT JOIN categories ON posts.category_id = categories.id
            LEFT JOIN users ON posts.author_id = users.id
            WHERE ''' + where_clause + '''
            ORDER BY posts.created_at DESC, posts.id DESC
            LIMIT ?
        '''
        params.append(per_page + 1)  # Fetch one extra to check if there's more

        cursor.execute(query, params)
        rows = cursor.fetchall()
        posts = [dict(row) for row in rows[:per_page]]  # Only return requested amount
        for _p in posts:
            _p['content_kind'] = get_content_kind(_p)
        has_more = len(rows) > per_page

        # 复合游标：时间 + id，保证同秒多篇文章翻页不漏
        next_cursor = None
        if posts:
            last = posts[-1]
            next_cursor = f"{last['created_at']}|{last['id']}"

        return {
            'posts': posts,
            'next_cursor': next_cursor,
            'has_more': has_more,
            'per_page': per_page
        }

def get_post_by_id(post_id, include_deleted=False):
    """Get a single post by ID with category and author information"""
    with get_db_context() as conn:
        cursor = conn.cursor()
        deleted_clause = '' if include_deleted else ' AND posts.deleted_at IS NULL'
        cursor.execute('''
            SELECT posts.*,
                   categories.name as category_name,
                   categories.id as category_id,
                   users.id as author_id,
                   users.username as author_username,
                   users.display_name as author_display_name,
                   users.avatar_url as author_avatar_url,
                   users.bio as author_bio
            FROM posts
            LEFT JOIN categories ON posts.category_id = categories.id
            LEFT JOIN users ON posts.author_id = users.id
            WHERE posts.id = ?''' + deleted_clause + '''
        ''', (post_id,))
        post = cursor.fetchone()
        if not post:
            return None
        data = dict(post)
        data['content_kind'] = get_content_kind(data)
        return data

def get_adjacent_posts(post_id):
    """
    获取相邻的上一篇/下一篇文章（仅已发布的公开博客文章，按 id 排序）

    Returns:
        dict: {'prev': {'id', 'title'} | None, 'next': {'id', 'title'} | None}
        prev 为较早一篇（id 更小），next 为较新一篇（id 更大）
    """
    with get_db_context() as conn:
        cursor = conn.cursor()
        base_where = "is_published = 1 AND post_type = 'blog' AND type = 'post' AND access_level = 'public' AND deleted_at IS NULL"
        cursor.execute(f'''
            SELECT id, title FROM posts
            WHERE id < ? AND {base_where}
            ORDER BY id DESC LIMIT 1
        ''', (post_id,))
        prev_post = cursor.fetchone()
        cursor.execute(f'''
            SELECT id, title FROM posts
            WHERE id > ? AND {base_where}
            ORDER BY id ASC LIMIT 1
        ''', (post_id,))
        next_post = cursor.fetchone()
        return {
            'prev': dict(prev_post) if prev_post else None,
            'next': dict(next_post) if next_post else None,
        }

def search_posts(query, include_drafts=False, page=1, per_page=20, post_type_filter='all'):
    """
    使用LIKE进行文章搜索（对中文支持更好）

    Args:
        query (str): 搜索关键词
        include_drafts (bool): 是否包含草稿。默认为False
        page (int): 页码。默认为1
        per_page (int): 每页数量。默认为20
        post_type_filter (str): 内容来源过滤。'all'（全部）/ 'blog'（博客）/ 'knowledge'（知识库）

    Returns:
        dict: 包含以下键：
            - 'posts': 文章列表（含 post_type 字段，用于标注来源）
            - 'total': 总结果数
            - 'page': 当前页码
            - 'per_page': 每页数量
            - 'total_pages': 总页数

    Note:
        - 使用LIKE而不是MATCH以获得更好的中文分词支持
        - 搜索范围包括标题和内容
        - 返回按创建时间倒序排列
    """
    with get_db_context() as conn:
        cursor = conn.cursor()

        # 构建LIKE搜索模式（对中文支持更好）；转义用户输入里的 % _ \ 通配符
        from backend.utils.text import escape_like
        search_pattern = f'%{escape_like(query)}%'
        where_conditions = ['posts.deleted_at IS NULL',
                             "(posts.title LIKE ? ESCAPE '\\' OR posts.content LIKE ? ESCAPE '\\')"]
        params = [search_pattern, search_pattern]

        if not include_drafts:
            where_conditions.append('posts.is_published = 1')

        # 内容来源过滤
        if post_type_filter in ('blog', 'knowledge'):
            where_conditions.append('posts.post_type = ?')
            params.append(post_type_filter)

        where_clause = ' AND '.join(where_conditions)

        # 计算总结果数
        count_query = f'''
            SELECT COUNT(*) as count
            FROM posts
            LEFT JOIN categories ON posts.category_id = categories.id
            WHERE {where_clause}
        '''
        cursor.execute(count_query, params)
        total_count = cursor.fetchone()['count']

        # 计算偏移量
        offset = (page - 1) * per_page

        # 获取当前页结果
        search_query = f'''
            SELECT posts.*, categories.name as category_name, categories.id as category_id
            FROM posts
            LEFT JOIN categories ON posts.category_id = categories.id
            WHERE {where_clause}
            ORDER BY posts.created_at DESC
            LIMIT ? OFFSET ?
        '''
        cursor.execute(search_query, params + [per_page, offset])

        posts = [dict(row) for row in cursor.fetchall()]

        return {
            'posts': posts,
            'total': total_count,
            'page': page,
            'per_page': per_page,
            'total_pages': (total_count + per_page - 1) // per_page if total_count > 0 else 1
        }

def get_posts_by_author(author_id, include_drafts=False, page=1, per_page=20, post_type='blog',
                        viewer_user_id=None, viewer_role=None):
    """获取指定作者的文章（默认仅博客空间）"""
    with get_db_context() as conn:
        cursor = conn.cursor()

        # 构建WHERE条件
        where_conditions = ['posts.deleted_at IS NULL', 'posts.author_id = ?']
        params = [author_id]

        if not include_drafts:
            where_conditions.append('posts.is_published = 1')

        private_cond, private_params = _private_visibility_conditions(viewer_user_id, viewer_role)
        if private_cond:
            where_conditions.append(private_cond)
            params.extend(private_params)

        if post_type is not None:
            where_conditions.append('posts.post_type = ?')
            params.append(post_type)

        where_clause = ' AND '.join(where_conditions)

        # 统计总数
        count_query = f'''
            SELECT COUNT(*) as count
            FROM posts
            WHERE {where_clause}
        '''
        cursor.execute(count_query, params)
        total_count = cursor.fetchone()['count']

        # 分页查询
        offset = (page - 1) * per_page
        query = f'''
            SELECT posts.*,
                   categories.name as category_name,
                   categories.id as category_id
            FROM posts
            LEFT JOIN categories ON posts.category_id = categories.id
            WHERE {where_clause}
            ORDER BY posts.created_at DESC
            LIMIT ? OFFSET ?
        '''
        cursor.execute(query, params + [per_page, offset])

        posts = [dict(row) for row in cursor.fetchall()]

        return {
            'posts': posts,
            'total': total_count,
            'page': page,
            'per_page': per_page,
            'total_pages': (total_count + per_page - 1) // per_page if total_count > 0 else 1
        }

def get_post_excerpt(post_content, max_length=200, content_format='html'):
    """获取文章摘要（统一纯文本处理并截断）"""
    return make_excerpt(post_content, max_length, content_format=content_format)

def post_listing_visibility(post, user_id=None, role=None):
    """判断查看者在列表/摘要场景下对某文章的可见程度。

    与 check_post_access 不同，列表场景无法逐个输入密码，因此密码保护文章
    只展示标题、不展示正文；私密文章对非作者/非管理员完全隐藏。

    Returns:
        str: 'full'（正文可见）/ 'title'（仅标题元数据）/ 'hidden'（完全不可见）
    """
    level = (post.get('access_level') or 'public')
    author_id = post.get('author_id')
    is_owner = user_id is not None and author_id is not None and user_id == author_id
    is_admin = role == 'admin'

    if level == 'public':
        return 'full'
    if is_owner or is_admin:
        return 'full'
    if level == 'private':
        return 'hidden'
    if level == 'login':
        return 'full' if user_id is not None else 'title'
    # password 或未知等级：保留标题，隐藏正文
    return 'title'


def sanitize_posts_for_viewer(posts, user_id=None, role=None):
    """按访问等级过滤/脱敏文章列表，去除敏感字段。

    - 始终移除 access_password（以及任何未来需要脱敏的字段）
    - 私密文章对非作者/非管理员不返回
    - 无权限查看正文的文章清空 content（并标记 content_restricted）
    """
    sanitized = []
    for post in posts or []:
        if hasattr(post, 'keys'):
            item = dict(post)
        else:
            item = dict(post)
        item.pop('access_password', None)
        visibility = post_listing_visibility(item, user_id=user_id, role=role)
        if visibility == 'hidden':
            continue
        if visibility != 'full':
            item['content'] = ''
            item['content_restricted'] = True
        sanitized.append(item)
    return sanitized

def check_post_access(post_id, user_id=None, session_passwords=None):
    """
    检查用户是否有权限访问文章

    Args:
        post_id: 文章ID
        user_id: 用户ID（可选）
        session_passwords: session中已解锁的密码列表（可选）

    Returns:
        dict: {'allowed': bool, 'reason': str}
    """
    with get_db_context() as conn:
        cursor = conn.cursor()

        cursor.execute('''
            SELECT access_level, access_password, author_id
            FROM posts
            WHERE id = ? AND deleted_at IS NULL
        ''', (post_id,))

        post = cursor.fetchone()

    if not post:
        return {'allowed': False, 'reason': '文章不存在'}

    access_level = post['access_level'] or 'public'
    access_password = post['access_password']
    author_id = post['author_id']

    # 公开文章
    if access_level == 'public':
        return {'allowed': True, 'reason': 'public'}

    # 私密文章：只有作者和管理员可见
    if access_level == 'private':
        if user_id:
            # 检查是否是作者或管理员
            with get_db_context() as conn:
                user = conn.execute('SELECT role FROM users WHERE id = ?', (user_id,)).fetchone()

            if user and (user_id == author_id or user['role'] == 'admin'):
                return {'allowed': True, 'reason': 'author_or_admin'}

        return {'allowed': False, 'reason': 'private'}

    # 登录用户可见
    if access_level == 'login':
        if user_id:
            return {'allowed': True, 'reason': 'logged_in'}
        return {'allowed': False, 'reason': 'login_required'}

    # 密码保护
    if access_level == 'password':
        # 只有作者可以直接访问（管理员也需要输入密码）
        if user_id and user_id == author_id:
            return {'allowed': True, 'reason': 'author'}

        # 检查session中是否有正确的密码
        if session_passwords and str(post_id) in session_passwords:
            return {'allowed': True, 'reason': 'password_verified'}

        return {'allowed': False, 'reason': 'password_required', 'has_password': bool(access_password)}

    return {'allowed': True, 'reason': 'unknown'}

def verify_post_password(post_id, password):
    """
    验证文章访问密码

    Args:
        post_id: 文章ID
        password: 输入的密码

    Returns:
        bool: 密码是否正确
    """
    import logging
    logger = logging.getLogger(__name__)

    with get_db_context() as conn:
        cursor = conn.cursor()

        cursor.execute('''
            SELECT access_password FROM posts
            WHERE id = ? AND access_level = 'password' AND deleted_at IS NULL
        ''', (post_id,))

        post = cursor.fetchone()

        if not post:
            logger.warning(f"[Password Verify] Post {post_id} not found or not password protected")
            return False

        if not post['access_password']:
            logger.warning(f"[Password Verify] Post {post_id} is password protected but has no password set")
            return False

        logger.info(f"[Password Verify] Post {post_id} checking password")
        result = verify_access_password(post['access_password'], password)
        logger.info(f"[Password Verify] Password match: {result}")

        return result


def _enqueue_companion_analysis(post_id, user_id=None):
    """保存日常记录后更新伴侣记忆；任何失败都不影响文章写入。"""
    try:
        from backend.tasks.companion_task import enqueue_companion_analysis
        enqueue_companion_analysis(post_id, user_id)
    except Exception:
        pass


# ==================== Embedding 钩子（best-effort，绝不阻断写路径） ====================

def _enqueue_post_embedding(post_id, post_type=None):
    """保存后异步更新向量；post_type='knowledge' 的归为 'doc'"""
    try:
        from backend.tasks.embedding_task import enqueue_embedding
        enqueue_embedding('doc' if post_type == 'knowledge' else 'post', post_id)
    except Exception:
        pass

def _remove_post_embedding(post_id):
    """删除文章时清理向量（post/doc 两种类型都清，覆盖 post_type 变更过的情况）"""
    try:
        from backend.tasks.embedding_task import remove_embedding
        remove_embedding('post', post_id)
        remove_embedding('doc', post_id)
    except Exception:
        pass
