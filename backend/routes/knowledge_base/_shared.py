"""knowledge_base 路由包共享常量与参数校验。"""


MAX_PLUGIN_CONTENT_BYTES = 1024 * 1024  # 1MB


def validate_content_length(content):
    """验证内容长度"""
    if len(content) > MAX_PLUGIN_CONTENT_BYTES:
        return False, f'Content too large (max {MAX_PLUGIN_CONTENT_BYTES} bytes)'
    return True, None
