"""三档模型路由：fast（抽取/反思/重排）、chat（日常对话）、reason（深复盘/整理/推理）。

规则：显式传入 provider 永远优先（兼容测试桩与调用方指定）；未传 provider 时按角色解析
companion_settings 里的 fast_model / reason_model / chat_model，未配置则回落到现有 ai_model。
"""

import logging

from backend.models import get_companion_settings, get_user_ai_config

logger = logging.getLogger(__name__)

ROLE_FAST = 'fast'
ROLE_CHAT = 'chat'
ROLE_REASON = 'reason'


def target_model_for_role(user_id, role=ROLE_CHAT):
    settings = get_companion_settings(user_id) or {}
    config = get_user_ai_config(user_id) or {}
    base_model = (config.get('ai_model') or '').strip()
    if role == ROLE_FAST:
        return (settings.get('fast_model') or '').strip() or base_model
    if role == ROLE_REASON:
        return ((settings.get('reason_model') or '').strip()
                or (settings.get('chat_model') or '').strip() or base_model)
    return (settings.get('chat_model') or '').strip() or base_model


def resolve_role_provider(user_id, role=ROLE_CHAT, provider=None):
    """按角色解析 provider；显式传入的 provider 原样返回。"""
    if provider is not None:
        return provider
    from backend.services.companion import llm as pkg

    target = target_model_for_role(user_id, role)
    if target:
        resolved = pkg.resolve_provider_for_model(user_id, target)
        if resolved is not None:
            return resolved
    return pkg.create_companion_provider(user_id)
