"""
管理后台路由

包括管理仪表板、文章管理、分类管理、标签管理、评论管理、
导入导出、用户管理等功能。业务实现位于 services，公共小工具见 ``_shared.py``。
"""

from flask import Blueprint

from backend.routes.admin._shared import (  # noqa: F401  （re-export 供子模块与外部使用）
    logger,
    auto_title as _auto_title,
    get_request_data,
    normalize_post_ids,
    filter_operable_post_ids,
    allowed_file,
    build_upload_response,
    validate_password_strength,
)


# 创建管理后台蓝图
admin_bp = Blueprint('admin', __name__, url_prefix='/admin')

# 移动端专用蓝图（无 CSRF 保护，使用 API Key 认证；路由见 media.py）
mobile_bp = Blueprint('mobile', __name__)


# 各功能子模块（在蓝图与共享助手就绪后导入，注册路由）
from . import posts, batch, media, taxonomy, comments, import_export, users, site, backup  # noqa: E402,F401
