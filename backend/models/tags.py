"""
Tag Model Functions

标签 CRUD 与文章-标签关联维护。
"""

import sqlite3

from .db import get_db_context
from backend.utils.model_cache import NS_TAGS, cached, invalidate

__all__ = [
    'create_tag',
    'get_all_tags',
    'get_tag_by_id',
    'get_popular_tags',
    'update_tag',
    'delete_tag',
    'set_post_tags',
    'get_post_tags',
    'get_posts_by_tag',
    'merge_tag',
]


def create_tag(name):
    """Create a new tag - refactored to use context manager"""
    try:
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'INSERT INTO tags (name) VALUES (?)',
                (name,)
            )
            tag_id = cursor.lastrowid
        invalidate(NS_TAGS)
        return tag_id
    except sqlite3.IntegrityError:
        return None

def get_all_tags(post_type=None, published_only=False, only_with_posts=False):
    """Get all tags with post count.

    Args:
        post_type (str, optional): 仅统计该 post_type 的文章（'blog'/'knowledge'）；None=全部
        published_only (bool): 仅统计已发布文章
        only_with_posts (bool): 仅返回至少有一篇符合条件文章的标签（过滤空标签）
    """
    key = (post_type, bool(published_only), bool(only_with_posts))
    return cached(NS_TAGS, ('all', key), lambda: _load_all_tags(post_type, published_only, only_with_posts))


def _load_all_tags(post_type=None, published_only=False, only_with_posts=False):
    conditions = ['p.deleted_at IS NULL']
    params = []
    if post_type:
        conditions.append('p.post_type = ?')
        params.append(post_type)
    if published_only:
        conditions.append('p.is_published = 1')
    where = ('WHERE ' + ' AND '.join(conditions)) if conditions else ''
    having = 'HAVING COUNT(pt.post_id) > 0' if only_with_posts else ''

    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT t.*, COUNT(pt.post_id) as post_count
            FROM tags t
            LEFT JOIN post_tags pt ON pt.tag_id = t.id
            LEFT JOIN posts p ON p.id = pt.post_id
            {where}
            GROUP BY t.id
            {having}
            ORDER BY name
        ''', params)
        tags = [dict(row) for row in cursor.fetchall()]
        return tags

def get_tag_by_id(tag_id):
    """Get a tag by ID"""
    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM tags WHERE id = ?', (tag_id,))
        tag = cursor.fetchone()
        return dict(tag) if tag else None

def get_popular_tags(limit=10, post_type='blog', published_only=True):
    """Get top tags by post count (hot tags).

    默认只统计已发布的博客文章，因此不会出现「只在知识库使用」的空标签。
    """
    key = (int(limit), post_type, bool(published_only))
    return cached(NS_TAGS, ('popular', key), lambda: _load_popular_tags(limit, post_type, published_only))


def _load_popular_tags(limit=10, post_type='blog', published_only=True):
    conditions = ['p.deleted_at IS NULL']
    params = []
    if post_type:
        conditions.append('p.post_type = ?')
        params.append(post_type)
    if published_only:
        conditions.append('p.is_published = 1')
    where = ('WHERE ' + ' AND '.join(conditions)) if conditions else ''

    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT t.*, COUNT(pt.post_id) as post_count
            FROM tags t
            JOIN post_tags pt ON pt.tag_id = t.id
            JOIN posts p ON p.id = pt.post_id
            {where}
            GROUP BY t.id
            HAVING COUNT(pt.post_id) > 0
            ORDER BY post_count DESC
            LIMIT ?
        ''', params + [limit])
        tags = [dict(row) for row in cursor.fetchall()]
        return tags


def update_tag(tag_id, name):
    """Update a tag - refactored to use context manager"""
    try:
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'UPDATE tags SET name = ? WHERE id = ?',
                (name, tag_id)
            )
            changed = cursor.rowcount > 0
        invalidate(NS_TAGS)
        return changed
    except sqlite3.IntegrityError:
        return False

def delete_tag(tag_id):
    """Delete a tag - refactored to use context manager"""
    with get_db_context() as conn:
        cursor = conn.cursor()
        # 外键未强制级联时，先清掉文章-标签关联，避免残留孤儿 post_tags
        cursor.execute('DELETE FROM post_tags WHERE tag_id = ?', (tag_id,))
        cursor.execute('DELETE FROM tags WHERE id = ?', (tag_id,))
    invalidate(NS_TAGS)

def merge_tag(source_id, target_id):
    """把源标签的文章关联迁移到目标标签，然后删除源标签。"""
    if source_id == target_id:
        return False
    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute('INSERT OR IGNORE INTO post_tags (post_id, tag_id) SELECT post_id, ? FROM post_tags WHERE tag_id = ?', (target_id, source_id))
        cursor.execute('DELETE FROM post_tags WHERE tag_id = ?', (source_id,))
        cursor.execute('DELETE FROM tags WHERE id = ?', (source_id,))
        changed = cursor.rowcount > 0
    invalidate(NS_TAGS)
    return changed


def set_post_tags(post_id, tag_names):
    """Set tags for a post (replace existing) - refactored to use context manager"""
    with get_db_context() as conn:
        cursor = conn.cursor()

        # Delete existing tag associations
        cursor.execute('DELETE FROM post_tags WHERE post_id = ?', (post_id,))

        # Add new tag associations
        for tag_name in tag_names:
            if not tag_name.strip():
                continue

            name = tag_name.strip()

            # Check if tag exists (inline query to avoid nested connection)
            cursor.execute('SELECT id FROM tags WHERE name = ?', (name,))
            result = cursor.fetchone()

            if result:
                tag_id = result[0]
            else:
                # Create tag inline (insert into tags table)
                try:
                    cursor.execute('INSERT INTO tags (name) VALUES (?)', (name,))
                    tag_id = cursor.lastrowid
                except sqlite3.IntegrityError:
                    # Tag was created by another process, get it again
                    cursor.execute('SELECT id FROM tags WHERE name = ?', (name,))
                    result = cursor.fetchone()
                    if result:
                        tag_id = result[0]
                    else:
                        tag_id = None

            if tag_id:
                cursor.execute(
                    'INSERT INTO post_tags (post_id, tag_id) VALUES (?, ?)',
                    (post_id, tag_id)
                )
    invalidate(NS_TAGS)

def get_post_tags(post_id):
    """Get all tags for a post"""
    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT tags.* FROM tags
            JOIN post_tags ON tags.id = post_tags.tag_id
            WHERE post_tags.post_id = ?
            ORDER BY tags.name
        ''', (post_id,))
        tags = [dict(row) for row in cursor.fetchall()]
        return tags

def get_posts_by_tag(tag_id, include_drafts=False, page=1, per_page=20, post_type='blog',
                     viewer_user_id=None, viewer_role=None):
    """Get all posts with a specific tag"""
    from .posts import _private_visibility_conditions
    with get_db_context() as conn:
        cursor = conn.cursor()

        # Build WHERE clause
        where_conditions = ['posts.deleted_at IS NULL', 'post_tags.tag_id = ?']
        params = [tag_id]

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

        # Count total posts
        count_query = f'''
            SELECT COUNT(*) as count
            FROM posts
            JOIN post_tags ON posts.id = post_tags.post_id
            WHERE {where_clause}
        '''
        cursor.execute(count_query, params)
        total_count = cursor.fetchone()['count']

        # Calculate offset
        offset = (page - 1) * per_page

        # Get posts for current page
        query = f'''
            SELECT posts.*, categories.name as category_name, categories.id as category_id
            FROM posts
            JOIN post_tags ON posts.id = post_tags.post_id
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
