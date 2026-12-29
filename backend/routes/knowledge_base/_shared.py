"""knowledge_base 路由包共享常量与参数校验。"""




VALID_ANNOTATION_COLORS = ['yellow', 'blue', 'green', 'pink', 'orange', 'purple']


VALID_ANNOTATION_TYPES = ['highlight', 'note', 'bookmark']


MAX_PLUGIN_CONTENT_BYTES = 1024 * 1024  # 1MB


def validate_annotation_data(annotation):
    """验证标注数据"""
    errors = []

    # Validate color
    color = annotation.get('color', 'yellow')
    if color not in VALID_ANNOTATION_COLORS:
        errors.append(f"Invalid color '{color}'. Must be one of: {', '.join(VALID_ANNOTATION_COLORS)}")

    # Validate annotation_type
    ann_type = annotation.get('annotation_type', 'highlight')
    if ann_type not in VALID_ANNOTATION_TYPES:
        errors.append(f"Invalid annotation_type '{ann_type}'. Must be one of: {', '.join(VALID_ANNOTATION_TYPES)}")

    return errors


def validate_content_length(content):
    """验证内容长度"""
    if len(content) > MAX_PLUGIN_CONTENT_BYTES:
        return False, f'Content too large (max {MAX_PLUGIN_CONTENT_BYTES} bytes)'
    return True, None
