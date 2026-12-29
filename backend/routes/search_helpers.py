"""
搜索辅助模块

统一关键词搜索（posts/docs）、语义搜索与相关内容推荐的公共逻辑，
供 API 蓝图（backend/routes/api.py）与搜索页路由（backend/routes/blog/）共用。
"""

import logging

from flask import url_for

from backend.ai_services.embeddings import embed_text, get_embedding_config
from backend.models import get_db_context, get_user_by_id, post_listing_visibility
from backend.models.embeddings import search_similar
from backend.utils.text import escape_like, make_excerpt

logger = logging.getLogger(__name__)

EXCERPT_LENGTH = 120
RELATED_MIN_TEXT_LENGTH = 20


class EmbeddingNotConfigured(Exception):
    """用户未配置或未启用 Embedding"""


class EmbeddingApiError(Exception):
    """Embedding API 调用失败"""


def _make_excerpt(content, length=EXCERPT_LENGTH):
    """将 HTML/纯文本内容截为纯文本摘要"""
    return make_excerpt(content, length)


def post_url(post_id):
    return url_for('blog.view_post', post_id=post_id)


def doc_url(doc_id):
    return url_for('knowledge.view_doc', doc_id=doc_id)


def unified_search(user_id, query, limit=6, user_role=None):
    """
    关键词（LIKE，大小写不敏感）搜索：博客文章 + 知识库文档。

    Returns:
        dict: {'posts': [...], 'docs': [...]}
    """
    result = {'posts': [], 'docs': []}
    if not query:
        return result

    if user_role is None:
        user = get_user_by_id(user_id)
        user_role = user.get('role') if user else None

    pattern = f'%{escape_like(query)}%'
    fetch_limit = min(max(limit * 4, limit + 20), 200)
    with get_db_context() as conn:
        try:
            cursor = conn.cursor()

            # 已发布的博客文章：SQL 预取后按查看者可见性过滤，避免受限文章占用 limit
            cursor.execute('''
                SELECT id, type, title, content, created_at, access_level, author_id
                FROM posts
                WHERE is_published = 1 AND post_type = 'blog' AND deleted_at IS NULL
                  AND (title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\')
                ORDER BY created_at DESC LIMIT ?
            ''', (pattern, pattern, fetch_limit))
            for row in cursor.fetchall():
                if len(result['posts']) >= limit:
                    break
                post = dict(row)
                visibility = post_listing_visibility(
                    post, user_id=user_id, role=user_role)
                if visibility == 'hidden':
                    continue
                result['posts'].append({
                    'id': post['id'],
                    'type': post['type'],
                    'title': post['title'],
                    'url': post_url(post['id']),
                    'excerpt': _make_excerpt(post['content']) if visibility == 'full' else '',
                    'date': post['created_at'],
                })

            # 当前用户的知识库文档（含未发布）
            cursor.execute('''
                SELECT id, title, content
                FROM posts
                WHERE post_type = 'knowledge' AND deleted_at IS NULL AND author_id = ?
                  AND (title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\')
                ORDER BY created_at DESC LIMIT ?
            ''', (user_id, pattern, pattern, limit))
            for row in cursor.fetchall():
                result['docs'].append({
                    'id': row['id'],
                    'title': row['title'],
                    'url': doc_url(row['id']),
                    'excerpt': _make_excerpt(row['content']),
                })

        finally:
            pass

        return result


def search_cards_and_annotations(user_id, query, limit=20):
    """关键词搜索当前用户的卡片和网页标注。"""
    result = {'cards': [], 'annotations': []}
    if not user_id or not query:
        return result
    pattern = f'%{escape_like(query)}%'
    with get_db_context() as conn:
        try:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT id, title, content, status, created_at
                FROM cards
                WHERE user_id = ? AND (title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\')
                ORDER BY created_at DESC LIMIT ?
            ''', (user_id, pattern, pattern, limit))
            for row in cursor.fetchall():
                result['cards'].append({
                    'id': row['id'],
                    'title': row['title'] or '未命名卡片',
                    'excerpt': _make_excerpt(row['content']),
                    'status': row['status'],
                    'date': row['created_at'],
                })
            cursor.execute('''
                SELECT id, source_url, annotation_text, note, created_at
                FROM card_annotations
                WHERE user_id = ? AND (annotation_text LIKE ? ESCAPE '\\' OR note LIKE ? ESCAPE '\\' OR source_url LIKE ? ESCAPE '\\')
                ORDER BY created_at DESC LIMIT ?
            ''', (user_id, pattern, pattern, pattern, limit))
            for row in cursor.fetchall():
                result['annotations'].append({
                    'id': row['id'],
                    'url': row['source_url'],
                    'title': _make_excerpt(row['annotation_text'] or row['note'] or row['source_url'], 80),
                    'excerpt': _make_excerpt(row['note'] or row['annotation_text'] or ''),
                    'date': row['created_at'],
                })
        finally:
            pass
        return result


def is_embedding_configured(user_id):
    """当前用户是否已配置并启用 Embedding"""
    config = get_embedding_config(user_id)
    return bool(config and config.get('enabled'))


def _get_viewer_role(user_id):
    user = get_user_by_id(user_id) if user_id is not None else None
    return user.get('role') if user else None


def _doc_visible_to_viewer(row, viewer_id, viewer_role):
    if viewer_role in ('admin', 'editor'):
        return True
    if row['is_published']:
        return True
    return viewer_id is not None and row['author_id'] == viewer_id


def _load_semantic_entities(matches, viewer_id=None, viewer_role=None):
    """
    将 search_similar 的结果 [(source_type, source_id, score)] 加载为
    分组实体 dict。结果按查看者的访问权限裁剪，与列表页规则一致。
    """
    groups = {'posts': [], 'docs': []}
    if not matches:
        return groups

    with get_db_context() as conn:
        try:
            cursor = conn.cursor()
            for source_type, source_id, score in matches:
                score = round(float(score), 3)
                if source_type == 'post':
                    cursor.execute('''
                        SELECT id, type, title, content, created_at, access_level, author_id
                        FROM posts WHERE id = ? AND is_published = 1 AND post_type = 'blog' AND deleted_at IS NULL
                    ''', (source_id,))
                    row = cursor.fetchone()
                    if not row:
                        continue
                    post = dict(row)
                    visibility = post_listing_visibility(post, user_id=viewer_id, role=viewer_role)
                    if visibility == 'hidden':
                        continue
                    groups['posts'].append({
                        'id': row['id'],
                        'type': row['type'],
                        'title': row['title'],
                        'url': post_url(row['id']),
                        'excerpt': _make_excerpt(row['content']) if visibility == 'full' else '',
                        'date': row['created_at'],
                        'score': score,
                    })
                elif source_type == 'doc':
                    cursor.execute('''
                        SELECT id, title, content, is_published, author_id
                        FROM posts WHERE id = ? AND post_type = 'knowledge' AND deleted_at IS NULL
                    ''', (source_id,))
                    row = cursor.fetchone()
                    if not row or not _doc_visible_to_viewer(row, viewer_id, viewer_role):
                        continue
                    groups['docs'].append({
                        'id': row['id'],
                        'title': row['title'],
                        'url': doc_url(row['id']),
                        'excerpt': _make_excerpt(row['content']),
                        'score': score,
                    })
        finally:
            pass

        return groups


def semantic_search(user_id, query, limit=20):
    """
    语义搜索：embed query -> search_similar -> 分组组装。

    Raises:
        EmbeddingNotConfigured: 未配置或未启用
        EmbeddingApiError: Embedding API 调用失败
    """
    if not is_embedding_configured(user_id):
        raise EmbeddingNotConfigured()

    config = get_embedding_config(user_id)
    try:
        vector = embed_text(query, config)
    except Exception as e:
        logger.error(f"embed_text failed in semantic_search: {e}")
        raise EmbeddingApiError(str(e))

    matches = search_similar(vector, top_k=limit, source_types=['post', 'doc'], model=config.get('model'))
    return _load_semantic_entities(matches, user_id, _get_viewer_role(user_id))


def find_related(user_id, text, exclude_type=None, exclude_id=None, limit=8):
    """
    查找与给定文本相关的实体（供“相关阅读/相关卡片”使用）。

    Raises:
        EmbeddingNotConfigured: 未配置或未启用
        EmbeddingApiError: Embedding API 调用失败
    """
    if not is_embedding_configured(user_id):
        raise EmbeddingNotConfigured()

    config = get_embedding_config(user_id)
    try:
        vector = embed_text(text, config)
    except Exception as e:
        logger.error(f"embed_text failed in find_related: {e}")
        raise EmbeddingApiError(str(e))

    matches = search_similar(vector, top_k=limit + 5, source_types=['post', 'doc'], model=config.get('model'))
    viewer_role = _get_viewer_role(user_id)

    items = []
    with get_db_context() as conn:
        try:
            cursor = conn.cursor()
            for source_type, source_id, score in matches:
                if exclude_type and exclude_id and source_type == exclude_type \
                        and source_id == exclude_id:
                    continue
                if source_type == 'post':
                    cursor.execute('''
                        SELECT id, title, content, access_level, author_id
                        FROM posts WHERE id = ? AND is_published = 1 AND post_type = 'blog' AND deleted_at IS NULL
                    ''', (source_id,))
                    row = cursor.fetchone()
                    if row and post_listing_visibility(
                            dict(row), user_id=user_id, role=viewer_role) != 'full':
                        row = None
                    url = post_url(source_id) if row else None
                elif source_type == 'doc':
                    cursor.execute('''
                        SELECT id, title, content, is_published, author_id
                        FROM posts WHERE id = ? AND post_type = 'knowledge' AND deleted_at IS NULL
                    ''', (source_id,))
                    row = cursor.fetchone()
                    if row and not _doc_visible_to_viewer(row, user_id, viewer_role):
                        row = None
                    url = doc_url(source_id) if row else None
                else:
                    continue

                if not row:
                    continue

                # 内容过短的实体没有参考价值，跳过
                full_text = f"{row['title'] or ''}{row['content'] or ''}"
                if len(full_text) < RELATED_MIN_TEXT_LENGTH:
                    continue

                items.append({
                    'source_type': source_type,
                    'source_id': source_id,
                    'title': row['title'],
                    'excerpt': _make_excerpt(row['content']),
                    'url': url,
                    'score': round(float(score), 3),
                })
                if len(items) >= limit:
                    break
        finally:
            pass

        return items
