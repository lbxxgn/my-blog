"""浏览器扩展采集插件 API 路由包（url_prefix 仍为 /knowledge_base）。

包含 plugin（扩展采集/最近采集/密钥校验）与 pages（历史快速记事与旧路径重定向）。
顶层兼容路径 /api/plugin/* 仍由 routes/legacy.py 通过 view_functions 转发。
原卡片（cards）与网页批注（card_annotations）API 已随统一内容模型废弃删除。
"""

from flask import Blueprint

knowledge_base_bp = Blueprint('knowledge_base', __name__)

from ._shared import (  # noqa: E402,F401
    MAX_PLUGIN_CONTENT_BYTES as MAX_PLUGIN_CONTENT_BYTES,
    validate_content_length as validate_content_length,
)
from .plugin import plugin_validate as plugin_validate
from .plugin import plugin_submit as plugin_submit
from .plugin import get_recent_captures as get_recent_captures
from .pages import quick_note as quick_note
from .pages import timeline as timeline
from .pages import incubator as incubator

from . import plugin, pages  # noqa: E402,F401

__all__ = [
    'knowledge_base_bp', 'MAX_PLUGIN_CONTENT_BYTES', 'validate_content_length',
    'plugin_validate', 'plugin_submit', 'get_recent_captures',
    'quick_note', 'timeline', 'incubator',
]
