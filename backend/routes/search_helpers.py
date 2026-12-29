"""兼容 re-export：实现已迁至 backend.services.web_search，新代码请直接引用服务层。"""

from backend.services.web_search import (
    EXCERPT_LENGTH as EXCERPT_LENGTH,
    RELATED_MIN_TEXT_LENGTH as RELATED_MIN_TEXT_LENGTH,
    EmbeddingApiError as EmbeddingApiError,
    EmbeddingNotConfigured as EmbeddingNotConfigured,
    doc_url as doc_url,
    find_related as find_related,
    is_embedding_configured as is_embedding_configured,
    post_url as post_url,
    search_cards_and_annotations as search_cards_and_annotations,
    semantic_search as semantic_search,
    unified_search as unified_search,
)

__all__ = [
    'EXCERPT_LENGTH', 'RELATED_MIN_TEXT_LENGTH', 'EmbeddingApiError', 'EmbeddingNotConfigured',
    'doc_url', 'find_related', 'is_embedding_configured', 'post_url',
    'search_cards_and_annotations', 'semantic_search', 'unified_search',
]
