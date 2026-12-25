"""个人伴侣的全屏对话、后台管理配置与私密 API。 - blueprint"""

import logging
from flask import Blueprint

logger = logging.getLogger(__name__)


companion_bp = Blueprint('companion', __name__)
