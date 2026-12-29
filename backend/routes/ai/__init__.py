"""AI 功能路由蓝图与兼容导出（提示词与启发式实现见 ai_services.structured_prompt）。"""

import logging
from flask import Blueprint

from backend.ai_services.structured_prompt import (
    _heuristic_summary as _heuristic_summary,
    _heuristic_tags as _heuristic_tags,
    _heuristic_title as _heuristic_title,
    _heuristic_type as _heuristic_type,
    _parse_json_block as _parse_json_block,
    _pick_category as _pick_category,
    _run_structured_prompt as _run_structured_prompt,
)

logger = logging.getLogger(__name__)
ai_bp = Blueprint('ai', __name__, url_prefix='/admin/ai')

__all__ = [
    'ai_bp', 'logger', '_heuristic_title', '_heuristic_summary', '_heuristic_type',
    '_heuristic_tags', '_pick_category', '_run_structured_prompt', '_parse_json_block',
]

from . import config, generation, organize, mentor, catalog  # noqa: E402,F401
