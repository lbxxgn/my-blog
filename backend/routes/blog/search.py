"""搜索（关键词 / 语义）（blog 蓝图子模块）。"""

from flask import render_template, request, session
from backend.models import (
    search_knowledge_docs,
)

from . import blog_bp, logger  # noqa: F401
from backend.services.post_media import get_optimized_image_url, get_optimized_image_url_cached, extract_post_image_urls, extract_post_excerpt, attach_post_excerpts, rewrite_post_image_sources, determine_mobile_image_layout, build_post_card_payload, build_post_card_payloads, serialize_post_for_json  # noqa: F401


@blog_bp.route('/search')
def search():
    """搜索文章（默认博客，支持 source=all/knowledge/semantic 切换来源）"""
    query = request.args.get('q', '').strip()
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    source = request.args.get('source', 'blog')  # blog / knowledge / all / semantic

    # 知识库是登录空间：匿名搜索只能命中博客，避免通过搜索页泄露知识库标题/摘要
    if source in ('knowledge', 'all') and not session.get('user_id'):
        source = 'blog'

    # 验证 per_page
    if per_page not in [10, 20, 40, 80]:
        per_page = 20

    if source == 'semantic':
        return _search_semantic(query, source)

    if not query:
        return render_template('search.html', query='', posts=None, pagination=None, source=source,
                               embedding_configured=False, semantic_items=None)

    user_id = session.get('user_id')
    kb_results = None
    card_results = []
    annotation_results = []

    if source == 'knowledge' and user_id:
        posts_data = search_knowledge_docs(
            query, viewer_id=user_id, viewer_role=session.get('role'),
            page=page, per_page=per_page,
        )
    elif source == 'all' and user_id:
        posts_data = _hybrid_blog_posts_page(query, user_id, session.get('role'), page, per_page)
        kb_results = search_knowledge_docs(
            query, viewer_id=user_id, viewer_role=session.get('role'),
            page=1, per_page=20,
        )
        attach_post_excerpts(kb_results.get('posts'), limit=200)
        from backend.services.web_search import search_cards_and_annotations
        extra = search_cards_and_annotations(user_id, query, limit=20)
        card_results = extra['cards']
        annotation_results = extra['annotations']
    else:
        posts_data = _hybrid_blog_posts_page(query, user_id, session.get('role'), page, per_page)

    # 计算分页信息
    start_item = (posts_data['page'] - 1) * posts_data['per_page'] + 1
    end_item = min(posts_data['page'] * posts_data['per_page'], posts_data['total'])

    # 计算显示的页码范围
    page_start = max(1, posts_data['page'] - 2)
    page_end = min(posts_data['total_pages'] + 1, posts_data['page'] + 3)
    page_range = list(range(page_start, page_end))
    show_ellipsis = posts_data['total_pages'] > posts_data['page'] + 2

    return render_template('search.html',
                         query=query,
                         posts=posts_data['posts'],
                         pagination=posts_data,
                         start_item=start_item,
                         end_item=end_item,
                         page_range=page_range,
                         show_ellipsis=show_ellipsis,
                         source=source,
                         embedding_configured=False,
                         semantic_items=None,
                         kb_results=kb_results,
                         card_results=card_results,
                         annotation_results=annotation_results)

def _hybrid_blog_posts_page(query, user_id, user_role, page, per_page):
    """博客搜索页关键词模式：只返回标题/正文真实包含关键词的结果（向量分仅参与命中项排序），保持模板字段与分页结构。"""
    from backend.services.agent.search import search_page

    page = max(1, int(page or 1))
    per_page = int(per_page or 20)
    raw_items, total = search_page(
        user_id, query, scopes=['blog'], limit=per_page, offset=(page - 1) * per_page,
        viewer_role=user_role, companion_scope=False, include_private_notes=True,
        published_only=True, strict_keyword=True,
    )
    posts_list = []
    for it in raw_items:
        posts_list.append({
            'id': it['id'],
            'post_type': 'blog',
            'type': it.get('type') or 'post',
            'title': it['title'],
            'created_at': it.get('created_at') or it.get('date'),
            'category_name': it.get('category_name') or '',
            'excerpt': '' if it.get('access_limited') else (it.get('snippet') or ''),
        })
    total_pages = (total + per_page - 1) // per_page if total else 0
    return {
        'posts': posts_list, 'total': total, 'page': page, 'per_page': per_page,
        'total_pages': total_pages,
    }


def _search_semantic(query, source):
    """语义搜索页：结果按相似度降序，不做分页与高亮"""
    from backend.services.web_search import (
        EmbeddingApiError,
        EmbeddingNotConfigured,
        is_embedding_configured,
        semantic_search,
    )

    user_id = session.get('user_id')
    embedding_configured = is_embedding_configured(user_id) if user_id else False
    semantic_items = None
    semantic_error = None

    if query and embedding_configured:
        try:
            groups = semantic_search(user_id, query, limit=20)
        except EmbeddingNotConfigured:
            groups = None
            semantic_error = 'not_configured'
        except EmbeddingApiError as exc:
            groups = None
            semantic_error = str(exc) or '语义检索服务暂时不可用'
        if groups is not None:
            semantic_items = []
            label_map = {'post': '博客', 'doc': '知识库'}
            for group_key, source_type in (('posts', 'post'), ('docs', 'doc')):
                for item in groups[group_key]:
                    semantic_items.append({
                        'title': item['title'],
                        'excerpt': item['excerpt'],
                        'url': item['url'],
                        'score': item['score'],
                        'source_label': label_map[source_type],
                    })
            semantic_items.sort(key=lambda x: x['score'], reverse=True)

    return render_template('search.html',
                           query=query,
                           posts=None,
                           pagination=None,
                           source=source,
                           embedding_configured=embedding_configured,
                           semantic_items=semantic_items,
                           semantic_error=semantic_error)
