"""
Category Model Functions

博客分类 CRUD。
"""

import sqlite3

from .db import get_db_context
from backend.utils.model_cache import NS_CATEGORIES, cached, invalidate

__all__ = [
    'create_category',
    'get_all_categories',
    'get_category_by_id',
    'get_category_by_name',
    'update_category',
    'delete_category',
    'merge_category',
]


def create_category(name):
    """创建分类并返回新分类 ID（名称重复时返回 None）。"""
    try:
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'INSERT INTO categories (name) VALUES (?)',
                (name,)
            )
            category_id = cursor.lastrowid
        invalidate(NS_CATEGORIES)
        return category_id
    except sqlite3.IntegrityError:
        return None

def get_all_categories(post_type=None, only_with_posts=False, space=None):
    """Get all categories with published post counts.

    Args:
        post_type (str, optional): 仅统计该 post_type 的文章（'blog'/'knowledge'）；
            None=全部类型（历史行为）
        only_with_posts (bool): 仅返回至少有一篇符合条件文章的分类（过滤空分类）
        space (str, optional): 仅返回该空间的分类（'blog'/'knowledge'）；None=全部
    """
    key = (post_type, bool(only_with_posts), space)
    return cached(NS_CATEGORIES, ('all', key), lambda: _load_all_categories(post_type, only_with_posts, space))


def _load_all_categories(post_type=None, only_with_posts=False, space=None):
    count_where = 'p.is_published = 1 AND p.deleted_at IS NULL'
    params = []
    if post_type:
        count_where += ' AND p.post_type = ?'
        params.append(post_type)

    count_sql = (f'(SELECT COUNT(*) FROM posts p '
                 f'WHERE p.category_id = c.id AND {count_where}) as post_count')

    outer_conditions = []
    if space:
        outer_conditions.append('c.space = ?')
    if only_with_posts:
        outer_conditions.append(
            f'c.id IN (SELECT p.category_id FROM posts p '
            f'WHERE p.category_id = c.id AND {count_where})')
    # 参数顺序：SELECT 中的 count 子查询在前，外层 WHERE 条件在后
    query_params = params + params if only_with_posts else params
    if space:
        query_params = query_params + [space]

    outer_where = ''
    if outer_conditions:
        outer_where = 'WHERE ' + ' AND '.join(outer_conditions)

    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT c.*, {count_sql}
            FROM categories c
            {outer_where}
            ORDER BY c.name
        ''', query_params)
        categories = [dict(row) for row in cursor.fetchall()]
        return categories

def get_category_by_id(category_id):
    """Get a category by ID with proper connection management"""
    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM categories WHERE id = ?', (category_id,))
        category = cursor.fetchone()
        return dict(category) if category else None

def get_category_by_name(category_name):
    """Get a category by name"""
    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM categories WHERE name = ?', (category_name,))
        category = cursor.fetchone()
        return dict(category) if category else None

def update_category(category_id, name):
    """Update a category - refactored to use context manager"""
    try:
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'UPDATE categories SET name = ? WHERE id = ?',
                (name, category_id)
            )
            changed = cursor.rowcount > 0
        invalidate(NS_CATEGORIES)
        return changed
    except sqlite3.IntegrityError:
        return False

def delete_category(category_id):
    """Delete a category - refactored to use context manager"""
    with get_db_context() as conn:
        cursor = conn.cursor()
        # First, unassign all posts from this category
        cursor.execute('UPDATE posts SET category_id = NULL WHERE category_id = ?', (category_id,))
        # Then delete the category
        cursor.execute('DELETE FROM categories WHERE id = ?', (category_id,))
    invalidate(NS_CATEGORIES)

def merge_category(source_id, target_id):
    """把源分类下的文章迁移到目标分类，然后删除源分类。"""
    if source_id == target_id:
        return False
    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute('UPDATE posts SET category_id = ? WHERE category_id = ?', (target_id, source_id))
        cursor.execute('DELETE FROM categories WHERE id = ?', (source_id,))
        changed = cursor.rowcount > 0
    invalidate(NS_CATEGORIES)
    return changed
