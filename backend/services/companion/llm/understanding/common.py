"""深度理解引擎的模型提示与结构化输出校验。 - common"""

import json
import re


def _provider(user_id, provider):
    if provider is not None:
        return provider
    from backend.services.companion.llm import create_companion_provider
    return create_companion_provider(user_id)


def _think(provider, level):
    """仅给支持 thinking_level 的 Provider 传思考档位（避免第三方桩函数报 TypeError）。"""
    from backend.services.companion.llm import text_call_options
    return text_call_options(provider, level)


def _json_dict(text):
    text = (text or '').strip()
    if text.startswith('```'):
        text = re.sub(r'^```[a-zA-Z]*\s*', '', text)
        text = re.sub(r'\s*```$', '', text).strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if not match:
            return None
        try:
            value = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return value if isinstance(value, dict) else None


def _clean(value, limit=1000):
    return ' '.join(str(value or '').split()).strip()[:limit]


def _int_ids(value, allowed, limit=20):
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if isinstance(item, bool):
            continue
        try:
            number = int(item)
        except (TypeError, ValueError):
            continue
        if number in allowed and number not in result:
            result.append(number)
        if len(result) >= limit:
            break
    return result


def _string_list(value, limit=5, item_limit=120):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        cleaned = _clean(item, item_limit)
        if cleaned and cleaned not in result:
            result.append(cleaned)
        if len(result) >= limit:
            break
    return result


def merge_usage(results):
    merged = {
        'tokens_used': 0,
        'input_tokens': 0,
        'output_tokens': 0,
        'cached_tokens': 0,
        'reasoning_tokens': 0,
        'model': None,
        'cost': 0,
        'currency': 'CNY',
        'cost_seen': False,
    }
    for result in results:
        if not isinstance(result, dict):
            continue
        for key in ('tokens_used', 'input_tokens', 'output_tokens', 'cached_tokens', 'reasoning_tokens'):
            value = result.get(key)
            if isinstance(value, (int, float)):
                merged[key] += value
        if result.get('model'):
            merged['model'] = result['model']
        if isinstance(result.get('cost'), (int, float)):
            merged['cost'] += result['cost']
            merged['cost_seen'] = True
        if result.get('currency'):
            merged['currency'] = result['currency']
    if not merged['cost_seen']:
        merged['cost'] = None
    merged.pop('cost_seen', None)
    return merged


def _json_mode(provider):
    """仅对声明支持 response_format 的真实 Provider 传 JSON 模式，兼容旧测试桩签名。"""
    if getattr(provider, 'SUPPORTS_RESPONSE_FORMAT', False):
        return {'response_format': {'type': 'json_object'}}
    return {}
