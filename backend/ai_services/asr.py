"""语音转写（OpenAI 兼容 /audio/transcriptions 接口，兼容 Whisper / Paraformer 等）与轻量结构化。"""

import logging
import os

from backend.ai_services.url_guard import validate_ai_base_url

logger = logging.getLogger(__name__)

DEFAULT_DASHSCOPE_BASE_URL = 'https://dashscope.aliyuncs.com/compatible-mode/v1'
DEFAULT_OPENAI_BASE_URL = 'https://api.openai.com/v1'


def get_asr_config(user_id):
    """获取用户的 ASR 配置：优先专用 asr_base_url / asr_model，回落当前 AI 供应商配置。

    注意 ``asr_base_url`` / ``asr_model`` 由智能体偏好（``get_agent_preferences``）读写，
    此前误用不含这两列的 ``get_companion_settings`` 读取，导致自定义 ASR 设置从未生效。
    """
    from backend.models import get_user_ai_config
    from backend.models.agent_platform import get_agent_preferences

    config = get_user_ai_config(user_id) or {}
    prefs = get_agent_preferences(user_id) or {}
    # 个人 asr_base_url 仅在持有本人个人密钥时生效；使用全局共享密钥时必须走官方供应商地址
    allow_personal_url = config.get('ai_api_key_source') == 'personal'
    personal_asr_url = (prefs.get('asr_base_url') or '').strip() if allow_personal_url else ''
    base_url = personal_asr_url or (config.get('ai_base_url') or '').strip()
    provider_id = (config.get('ai_provider') or '').strip().lower()
    if not base_url:
        if provider_id == 'dashscope':
            base_url = DEFAULT_DASHSCOPE_BASE_URL
        elif provider_id in ('openai', ''):
            base_url = DEFAULT_OPENAI_BASE_URL
        else:
            try:
                from backend.models import get_catalog
                for item in get_catalog(include_disabled=True):
                    if item.get('id') == provider_id and item.get('base_url'):
                        base_url = item['base_url']
                        break
            except Exception:
                pass
    model = (
        (prefs.get('asr_model') or '').strip()
        or os.environ.get('ASR_MODEL', '').strip()
        or ('paraformer-v2' if 'aliyuncs.com' in base_url else 'whisper-1')
    )
    return {
        'api_key': config.get('ai_api_key') or '',
        'base_url': base_url,
        'model': model,
        'provider': provider_id,
    }


def transcribe_audio(file_path, user_id=None, config=None):
    """把音频文件转写为原始文本；失败抛异常由调用方决定重试或报错，绝不静默吞掉。"""
    from openai import OpenAI
    from backend.config import AI_REQUEST_TIMEOUT

    cfg = dict(config or (get_asr_config(user_id) if user_id else {}))
    api_key = cfg.get('api_key') or ''
    base_url = cfg.get('base_url') or DEFAULT_OPENAI_BASE_URL
    model = cfg.get('model') or 'whisper-1'
    if not api_key:
        raise ValueError('未配置可用于语音识别的 API Key，请在 AI 设置中配置模型密钥')
    validate_ai_base_url(base_url)

    client = OpenAI(api_key=api_key, base_url=base_url, timeout=max(float(AI_REQUEST_TIMEOUT), 90.0), max_retries=1)
    with open(file_path, 'rb') as fh:
        resp = client.audio.transcriptions.create(model=model, file=fh)
    text = getattr(resp, 'text', None)
    if text is None and isinstance(resp, dict):
        text = resp.get('text')
    text = (text or '').strip()
    if not text:
        raise ValueError('语音识别结果为空，请靠近麦克风再说一次或改用文字输入')
    return text


def structure_journal_transcript(user_id, raw_text, provider=None):
    """用 fast 模型把语音原文整理成 clean_text/mood/energy/tags；任何失败回退原文不阻塞保存。"""
    raw_text = (raw_text or '').strip()
    fallback = {'clean_text': raw_text, 'mood': '', 'energy': None, 'tags': []}
    if len(raw_text) < 8:
        return fallback, {}
    try:
        from backend.services.agent.models import resolve_role_provider
        from backend.services.companion.llm.understanding import _json_dict
        from backend.services.companion.llm.understanding import _json_mode
        from backend.services.companion.llm.understanding import _think

        prov = resolve_role_provider(user_id, 'fast', provider=provider)
        prompt = f"""请把下面这段语音转写原文整理成一条干净的日常记录，不要增删事实、不要心理分析。

【原文】
{raw_text[:4000]}

只返回 JSON：
{{"clean_text":"去除口头重复词和语气词后的通顺原文（保留人名、数字、时间），不超过 800 字","mood":"简短情绪词（如 平静、疲惫、期待），读不出留空","energy":3,"tags":["1~4个主题标签"]}}
energy 为 1~5 整数或 null（读不出精力状态给 null）。"""
        res = prov.generate_text(
            prompt,
            system_prompt='你是语音速记整理员，只做忠实清理与轻量标签，绝不改写意思。只输出 JSON。',
            temperature=0.2, max_tokens=700,
            **_json_mode(prov), **_think(prov, 'off'),
        )
        data = _json_dict(res.get('text')) or {}
        clean = str(data.get('clean_text') or '').strip() or raw_text
        mood = str(data.get('mood') or '').strip()[:30]
        energy = data.get('energy')
        try:
            energy = min(5, max(1, int(energy))) if energy is not None else None
        except (TypeError, ValueError):
            energy = None
        tags = [str(t).strip()[:20] for t in (data.get('tags') or []) if str(t or '').strip()][:6] if isinstance(data.get('tags'), list) else []
        return {'clean_text': clean[:2000], 'mood': mood, 'energy': energy, 'tags': tags}, res
    except Exception as exc:
        logger.info('语音速记结构化跳过，使用原文: %s', exc)
        return fallback, {}
