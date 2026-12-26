"""个人成长伴侣的提示词与模型调用。 - common"""

import json
import re
from backend.models import get_user_ai_config
from backend.ai_services import TagGenerator


class CompanionAINotConfigured(Exception):
    pass


def _provider_from_saved_model(user_id, model_name):
    """优先按模型名反查用户已保存的多供应商配置，命中则直接使用对应供应商的密钥与 Base URL。"""
    model_name = (model_name or '').strip()
    if not model_name:
        return None
    try:
        from backend.models import get_provider, list_user_ai_providers
        config = get_user_ai_config(user_id)
        if not config or not config.get('ai_tag_generation_enabled') or not config.get('ai_api_key'):
            return None
        for item in list_user_ai_providers(user_id, include_secret=True):
            if item.get('model') != model_name or not item.get('api_key'):
                continue
            provider_info = get_provider(item['provider'])
            if not provider_info or not provider_info.get('enabled'):
                continue
            return TagGenerator.create_provider(
                item['provider'],
                item['api_key'],
                model_name,
                base_url=item.get('base_url'),
            )
    except Exception:
        return None
    return None


def resolve_provider_for_model(user_id, model_name, provider=None):
    """解析指定模型对应的 provider：显式 provider 只覆盖模型名，否则优先匹配已保存供应商配置。"""
    model_name = (model_name or '').strip()
    if provider is None and model_name:
        matched = _provider_from_saved_model(user_id, model_name)
        if matched is not None:
            return matched
    if provider is not None:
        base = provider
    else:
        from backend.ai_services import companion as pkg
        base = pkg.create_companion_provider(user_id)
    if model_name and getattr(base, 'model', None) != model_name and hasattr(base, 'model'):
        import copy
        base = copy.copy(base)
        base.model = model_name
    return base


def create_companion_provider(user_id, use_chat_model=False):
    config = get_user_ai_config(user_id)
    if not config or not config.get('ai_tag_generation_enabled') or not config.get('ai_api_key'):
        raise CompanionAINotConfigured('请先在 AI 设置中启用并配置对话模型')
    model = config.get('ai_model')
    if use_chat_model:
        try:
            from backend.models import get_companion_settings
            override = (get_companion_settings(user_id).get('chat_model') or '').strip()
        except Exception:
            override = ''
        if override:
            matched = _provider_from_saved_model(user_id, override)
            if matched is not None:
                return matched
            model = override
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
