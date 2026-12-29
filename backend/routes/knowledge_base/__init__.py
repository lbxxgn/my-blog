"""扩展插件与卡片 API 路由包（url_prefix 仍为 /knowledge_base）。

拆分为 plugin / cards / pages 子模块；蓝图名、所有 URL、HTTP 方法与 endpoint 保持不变。
顶层兼容路径 /api/plugin/*、/api/cards/* 仍由 routes/legacy.py 通过 view_functions 转发。
"""

from flask import Blueprint

knowledge_base_bp = Blueprint('knowledge_base', __name__)

from ._shared import (  # noqa: E402,F401
    MAX_PLUGIN_CONTENT_BYTES as MAX_PLUGIN_CONTENT_BYTES,
    VALID_ANNOTATION_COLORS as VALID_ANNOTATION_COLORS,
    VALID_ANNOTATION_TYPES as VALID_ANNOTATION_TYPES,
    validate_annotation_data as validate_annotation_data,
    validate_content_length as validate_content_length,
)
from .plugin import plugin_validate as plugin_validate
from .plugin import plugin_submit as plugin_submit
from .plugin import sync_annotations as sync_annotations
from .plugin import get_annotations as get_annotations
from .plugin import get_recent_captures as get_recent_captures
from .cards import api_create_card as api_create_card
from .cards import card_list as card_list
from .cards import card_detail as card_detail
from .cards import card_status as card_status
from .cards import merge_cards as merge_cards
from .cards import generate_card_tags as generate_card_tags
from .cards import ai_merge_cards as ai_merge_cards
from .cards import convert_card_to_post as convert_card_to_post
from .pages import quick_note as quick_note
from .pages import timeline as timeline
from .pages import incubator as incubator

from . import plugin, cards, pages  # noqa: E402,F401

__all__ = ['knowledge_base_bp'] + ['MAX_PLUGIN_CONTENT_BYTES', 'VALID_ANNOTATION_COLORS', 'VALID_ANNOTATION_TYPES', 'ai_merge_cards', 'api_create_card', 'card_detail', 'card_list', 'card_status', 'convert_card_to_post', 'generate_card_tags', 'get_annotations', 'get_recent_captures', 'incubator', 'merge_cards', 'plugin_submit', 'plugin_validate', 'quick_note', 'sync_annotations', 'timeline', 'validate_annotation_data', 'validate_content_length']
