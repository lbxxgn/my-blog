"""个人成长伴侣的提示词与模型调用。 - common"""

import json
import re
from backend.models import get_user_ai_config
from backend.ai_services import TagGenerator


class CompanionAINotConfigured(Exception):
    pass


def create_companion_provider(user_id, use_chat_model=False):
    config = get_user_ai_config(user_id)
    if not config or not config.get('ai_tag_generation_enabled') or not config.get('ai_api_key'):
        raise CompanionAINotConfigured('请先在 AI 设置中启用并配置对话模型')
    model = config.get('ai_model')
    if use_chat_model:
        try:
            from backend.models import get_companion_settings
            model = get_companion_settings(user_id).get('chat_model') or model
        except Exception:
            pass
    return TagGenerator.create_provider(
        config.get('ai_provider', 'dashscope'),
        config['ai_api_key'],
        model,
        base_url=config.get('ai_base_url'),
    )


def resolve_provider(user_id, provider=None):
    """延迟从门面解析 provider，保留测试对 backend.ai_services.companion.create_companion_provider 的替换。"""
    if provider is not None:
        return provider
    from backend.ai_services import companion as pkg
    return pkg.create_companion_provider(user_id)


def text_call_options(provider, thinking_level='default'):
    """只为支持 thinking_level 的 Provider 传递该参数，避免自定义测试桩或第三方实现报 TypeError。"""
    if thinking_level and thinking_level != 'default' and getattr(
            provider, 'SUPPORTS_THINKING_LEVEL', False):
        return {'thinking_level': thinking_level}
    return {}


def _json_object(text, error_message):
    text = (text or '').strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if not match:
            raise ValueError(error_message)
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            raise ValueError(error_message) from None
    if not isinstance(data, dict):
        raise ValueError(error_message)
    return data


def _clean_text(value, max_length=2000):
    if not isinstance(value, str):
        return ''
    return ' '.join(value.split()).strip()[:max_length]


def _clean_list(value, max_items=8, max_length=400):
    if isinstance(value, str):
        value = [value] if value.strip() else []
    if not isinstance(value, list):
        return []
    items = []
    for item in value:
        cleaned = _clean_text(item, max_length)
        if cleaned and cleaned not in items:
            items.append(cleaned)
        if len(items) >= max_items:
            break
    return items
