"""
公开博客路由蓝图。

图片优化 URL、正文响应式属性与卡片序列化实现位于 backend.services.post_media；
此处仅创建蓝图、保留兼容 re-export 并导入各子模块以注册路由。
"""

import logging
from flask import Blueprint

from backend.services.post_media import (
    attach_post_excerpts as attach_post_excerpts,
    build_post_card_payload as build_post_card_payload,
    build_post_card_payloads as build_post_card_payloads,
    determine_mobile_image_layout as determine_mobile_image_layout,
    extract_post_excerpt as extract_post_excerpt,
    extract_post_image_urls as extract_post_image_urls,
    get_hdr_source_url as get_hdr_source_url,
    get_image_dimensions as get_image_dimensions,
    get_optimized_image_url as get_optimized_image_url,
    get_optimized_image_url_cached as get_optimized_image_url_cached,
    get_optimized_srcset as get_optimized_srcset,
    is_panorama_image as is_panorama_image,
    rewrite_post_image_sources as rewrite_post_image_sources,
    serialize_post_for_json as serialize_post_for_json,
)

logger = logging.getLogger(__name__)
blog_bp = Blueprint('blog', __name__)

__all__ = ['blog_bp', 'logger'] + ['extract_post_excerpt', 'attach_post_excerpts', 'extract_post_image_urls', 'build_post_card_payload', 'build_post_card_payloads', 'serialize_post_for_json', 'get_optimized_image_url', 'get_optimized_image_url_cached', 'get_optimized_srcset', 'get_hdr_source_url', 'get_image_dimensions', 'is_panorama_image', 'determine_mobile_image_layout', 'rewrite_post_image_sources']

from . import feed, post_detail, search, mobile  # noqa: E402,F401
