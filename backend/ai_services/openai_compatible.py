"""
OpenAI 兼容 API 的共享 Provider 基类

DashScope / DeepSeek 等均提供 OpenAI 兼容的 chat completions API，
各实现仅有 BASE_URL、模型定价表、币种等差异。本基类收敛公共逻辑，
子类只需声明类属性（参考 dashscope_provider 的既有范式）。

新增 OpenAI 兼容服务商时，继承本类并设置：
    PROVIDER_NAME / BASE_URL / DEFAULT_MODEL / COST_PER_1K_TOKENS / CURRENCY
"""

import json
import logging
import re
import threading
from typing import Dict, List, Optional

from .base import BaseLLMProvider

logger = logging.getLogger(__name__)

_SHARED_CLIENTS = {}
_SHARED_CLIENTS_LOCK = threading.Lock()
# 仅允许 temperature=1 的模型（如火山方舟上的部分 Kimi/思考模型）：首次 400 后记住，避免每次先报错再重试
_TEMPERATURE_FIXED_MODELS = set()
# 按 (base_url, model, thinking_disabled) 记忆接口要求的温度：如火山 Kimi 思考开要求 1、思考关要求 0.6
_TEMPERATURE_REQUIRED_BY_MODE = {}


class OpenAICompatibleProvider(BaseLLMProvider):
    """基于 OpenAI SDK 的兼容 API Provider 基类"""

    # ---- 子类必须/可选覆盖的类属性 ----
    PROVIDER_NAME = 'OpenAI-compatible'
    BASE_URL = None                    # None 表示使用 OpenAI 官方端点
    DEFAULT_MODEL = None               # 子类必须设置
    COST_PER_1K_TOKENS = {}
    DEFAULT_PRICING = {'input': 0.001, 'output': 0.002}
    EXTRA_VALID_MODELS = []            # 定价表之外额外认可的型号（仅用于告警）
    ALLOW_ANY_MODEL = False            # 目录允许自定义模型时不校验模型清单
    SUPPORTS_THINKING_LEVEL = True     # 支持 generate_text/chat_messages 的 thinking_level 参数
    SUPPORTS_CHAT_TOOLS = True         # chat_messages 支持 OpenAI function calling（tools 参数）
    SUPPORTS_RESPONSE_FORMAT = True    # chat/generate_text 支持 response_format={'type':'json_object'}
    API_KEY_PREFIX = 'sk-'             # API key 预期前缀，None 表示不检查
    CURRENCY = 'USD'
    CURRENCY_SYMBOL = '$'

    def __init__(self, api_key: str, model: str = None, base_url: str = None,
                 pricing: Dict[str, float] = None, currency: str = None,
                 currency_symbol: str = None, valid_models: List[str] = None,
                 allow_any_model: bool = False, fixed_temperature: float = None,
                 catalog_provider_slug: str = None):
        super().__init__(api_key, model or self.DEFAULT_MODEL)

        # 模型级固定温度（来自 ai_models.temperature）：None 表示跟随各功能场景默认温度
        self.fixed_temperature = fixed_temperature
        self.catalog_provider_slug = catalog_provider_slug or None

        # 目录配置优先于 Provider 类默认值
        if base_url:
            self.BASE_URL = base_url.rstrip('/')
        if pricing:
            self.COST_PER_1K_TOKENS = {self.model: dict(pricing)}
            self.DEFAULT_PRICING = dict(pricing)
        if currency:
            self.CURRENCY = currency
        if currency_symbol:
            self.CURRENCY_SYMBOL = currency_symbol
        if valid_models is not None:
            self.EXTRA_VALID_MODELS = list(valid_models)
        if allow_any_model:
            self.ALLOW_ANY_MODEL = True

        self.client = None
        self._init_client()

    def _init_client(self):
        """初始化 OpenAI 兼容客户端"""
        try:
            from openai import OpenAI

            if not self.api_key or not isinstance(self.api_key, str):
                raise ValueError("API密钥格式无效：密钥不能为空")

            if self.API_KEY_PREFIX and not self.api_key.startswith(self.API_KEY_PREFIX):
                logger.warning(f"API key may be invalid (doesn't start with '{self.API_KEY_PREFIX}')")

            if not self.ALLOW_ANY_MODEL:
                valid_models = list(self.COST_PER_1K_TOKENS.keys()) + list(self.EXTRA_VALID_MODELS)
                if valid_models and self.model not in valid_models:
                    logger.warning(
                        f"Model '{self.model}' may not be valid. "
                        f"Supported models: {valid_models}"
                    )

            from backend.config import AI_REQUEST_MAX_RETRIES, AI_REQUEST_TIMEOUT

            client_kwargs = {
                'api_key': self.api_key,
                'timeout': AI_REQUEST_TIMEOUT,
                'max_retries': AI_REQUEST_MAX_RETRIES,
            }
            if self.BASE_URL:
                client_kwargs['base_url'] = self.BASE_URL
            cache_key = (
                OpenAI, client_kwargs.get('api_key'), client_kwargs.get('base_url'),
                client_kwargs.get('timeout'), client_kwargs.get('max_retries'),
            )
            with _SHARED_CLIENTS_LOCK:
                client = _SHARED_CLIENTS.get(cache_key)
                if client is None:
                    client = OpenAI(**client_kwargs)
                    if len(_SHARED_CLIENTS) >= 32:
                        _SHARED_CLIENTS.pop(next(iter(_SHARED_CLIENTS)))
                    _SHARED_CLIENTS[cache_key] = client
            self.client = client
            logger.debug(f"{self.PROVIDER_NAME} client ready with model: {self.model}")
        except ImportError:
            logger.error("OpenAI library not installed. Run: pip install openai")
            raise
        except Exception as e:
            logger.error(f"Failed to initialize {self.PROVIDER_NAME} client: {str(e)}")
            raise

    def _thinking_extra_body(self, thinking_level: str) -> Optional[Dict]:
        """把统一的思考档位映射为 extra_body（不依赖特定版本 openai SDK 的参数签名）。

        DeepSeek（含自建/反代指向 api.deepseek.com 的 custom provider）支持：
        - off / none：关闭思考，避免思维链占用输出额度与「公文腔」；
        - low / high / max：开启思考并指定强度。
        智谱 GLM 支持 thinking.type 与 reasoning_effort（其中 GLM-4.7、GLM-5.3+ 强制思考，
        不能传 disabled，off 退化为 reasoning_effort='low'）。
        火山方舟（volces.com，含托管的 Kimi/DeepSeek/Doubao）统一使用 thinking.type，
        思考强度通过 reasoning_effort 控制（max 映射为 high，避免部分模型不认 max 档位）。
        其他服务商暂不强行注入私有参数，保持原有行为。
        """
        level = (thinking_level or 'default').strip().lower()
        if level in ('', 'default'):
            return None
        base_url = (self.BASE_URL or '').lower()
        model = (self.model or '').lower()
        if 'volces.com' in base_url:
            if level in ('off', 'none'):
                return {'thinking': {'type': 'disabled'}}
            if level in ('low', 'high', 'max'):
                effort = 'low' if level == 'low' else 'high'
                return {'thinking': {'type': 'enabled'}, 'reasoning_effort': effort}
            raise ValueError(f"不支持的思考强度档位: {thinking_level}")
        if 'glm' in model or 'bigmodel.cn' in base_url or 'z.ai' in base_url:
            forced = bool(re.search(r'glm-(?:4\.7|5\.(?:[3-9]|\d{2,}))', model))
            supports_effort = bool(re.search(r'glm-(?:4\.7|5\.(?:[2-9]|\d{2,}))', model))
            is_dashscope = 'aliyuncs.com' in base_url
            if level in ('off', 'none'):
                if forced:
                    body = {'enable_thinking': True} if is_dashscope else {'thinking': {'type': 'enabled'}}
                    if supports_effort:
                        body['reasoning_effort'] = 'low'
                    return body
                return {'enable_thinking': False} if is_dashscope else {'thinking': {'type': 'disabled'}}
            if level in ('low', 'high', 'max'):
                body = {'enable_thinking': True} if is_dashscope else {'thinking': {'type': 'enabled'}}
                if supports_effort:
                    body['reasoning_effort'] = level
                return body
            raise ValueError(f"不支持的思考强度档位: {thinking_level}")
        if 'deepseek' in base_url:
            if level in ('off', 'none'):
                return {'thinking': {'type': 'disabled'}, 'reasoning_effort': 'none'}
            if level in ('low', 'high', 'max'):
                return {'thinking': {'type': 'enabled'}, 'reasoning_effort': level}
            raise ValueError(f"不支持的思考强度档位: {thinking_level}")
        if 'dashscope.aliyuncs.com' in base_url or 'aliyuncs.com' in base_url:
            if level in ('off', 'none'):
                return {'enable_thinking': False}
            if level in ('low', 'high', 'max'):
                return {'enable_thinking': True}
            raise ValueError(f"不支持的思考强度档位: {thinking_level}")
        return None

    def set_model(self, model_name):
        """切换模型时同步模型级固定温度设置（供伴侣的 chat/fast/reason 模型覆盖使用）。"""
        self.model = model_name
        if not self.catalog_provider_slug or not model_name:
            return
        try:
            from backend.models.ai_catalog import resolve_model
            spec = resolve_model(self.catalog_provider_slug, model_name)
            if spec is not None:
                self.fixed_temperature = spec.get('temperature')
        except Exception:
            pass

    def _temperature_fixed_key(self):
        return (self.BASE_URL or '', self.model or '')

    @staticmethod
    def _thinking_disabled_in(kwargs) -> bool:
        extra = kwargs.get('extra_body')
        thinking = extra.get('thinking') if isinstance(extra, dict) else None
        return isinstance(thinking, dict) and thinking.get('type') == 'disabled'

    @staticmethod
    def _required_temperature_from_error(exc):
        message = str(exc)
        m = re.search(r'`?temperature`?\s+only\s+([0-9]+(?:\.[0-9]+)?)\s+is\s+allowed', message, re.I)
        if m:
            return float(m.group(1))
        m2 = re.search(r'`?temperature`?\s+must\s+be\s+([0-9]+(?:\.[0-9]+)?)', message, re.I)
        if m2:
            return float(m2.group(1))
        return None

    @staticmethod
    def _is_temperature_restricted_error(exc) -> bool:
        """模型对 temperature 有固定值限制（如火山 Kimi 思考开仅允许 1、思考关仅允许 0.6）。"""
        message = str(exc).lower()
        if 'temperature' not in message:
            return False
        if OpenAICompatibleProvider._required_temperature_from_error(exc) is not None:
            return True
        return 'temperature' in message and ('not support' in message or 'unsupported' in message)

    @staticmethod
    def _is_response_format_unsupported_error(exc) -> bool:
        """仅当错误明确指向 response_format/json 模式时才降级，避免把其他 400 误判。"""
        message = str(exc).lower()
        return ('response_format' in message or 'response format' in message
                or 'json_object' in message or 'json mode' in message or 'json_mode' in message)

    def _create_completion(self, kwargs):
        """统一发起 chat.completions.create，处理模型固定温度与按思考开/关区分的温度限制。"""
        key = self._temperature_fixed_key()
        thinking_disabled = self._thinking_disabled_in(kwargs)
        mode_key = (key[0], key[1], thinking_disabled)
        has_temperature = 'temperature' in kwargs and kwargs.get('temperature') is not None
        temperature = kwargs.get('temperature')

        # 模型目录里显式配置的固定温度优先
        if self.fixed_temperature is not None and has_temperature:
            kwargs = {**kwargs, 'temperature': self.fixed_temperature}
            temperature = self.fixed_temperature

        # 已学习到的接口限制（按思考开/关分别记忆，避免 0.6 与 1 互相覆盖）
        with _SHARED_CLIENTS_LOCK:
            learned_temp = _TEMPERATURE_REQUIRED_BY_MODE.get(mode_key)
        if has_temperature and learned_temp is not None and float(temperature) != learned_temp:
            kwargs = {**kwargs, 'temperature': learned_temp}
            temperature = learned_temp
        elif (has_temperature and not thinking_disabled and temperature != 1
                and key in _TEMPERATURE_FIXED_MODELS):
            kwargs = {**kwargs, 'temperature': 1}
            temperature = 1

        try:
            return self.client.chat.completions.create(**kwargs)
        except Exception as exc:
            if not has_temperature:
                raise
            required_temp = self._required_temperature_from_error(exc)
            if required_temp is not None and float(kwargs.get('temperature')) != required_temp:
                with _SHARED_CLIENTS_LOCK:
                    if required_temp == 1:
                        _TEMPERATURE_FIXED_MODELS.add(key)
                        _TEMPERATURE_REQUIRED_BY_MODE.pop(mode_key, None)
                    else:
                        _TEMPERATURE_REQUIRED_BY_MODE[mode_key] = required_temp
                logger.info('%s 模型 %s（思考关闭=%s）仅允许 temperature=%s，自动调整后重试',
                            self.PROVIDER_NAME, self.model, thinking_disabled, required_temp)
                return self.client.chat.completions.create(**{**kwargs, 'temperature': required_temp})
            raise

    def _chat(self, system_prompt: str, user_prompt: str,
              temperature: float, max_tokens: int,
              thinking_level: str = 'default',
              response_format: Optional[Dict] = None):
        """发起一次 chat completion，返回 (文本, usage)"""
        kwargs = {
            'model': self.model,
            'messages': [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            'temperature': temperature,
            'max_tokens': max_tokens,
        }
        if response_format:
            kwargs['response_format'] = response_format
        extra_body = self._thinking_extra_body(thinking_level)
        if extra_body:
            kwargs['extra_body'] = extra_body
        response = self._create_completion(kwargs)
        return (response.choices[0].message.content or '').strip(), response.usage

    def chat_messages(self, messages: List[Dict[str, str]],
                      temperature: float = 0.9, max_tokens: int = 2000,
                      thinking_level: str = 'default',
                      response_format: Optional[Dict] = None,
                      tools: Optional[List[Dict]] = None,
                      tool_choice: Optional[str] = None) -> Dict[str, any]:
        """按真实 user/assistant/system 角色序列对话（用于伴侣自然多轮，而非单条 prompt 塞历史）。

        传入 tools 时走 OpenAI function calling，返回中附带 tool_calls（list[dict]）。
        """
        if not self.client:
            self._init_client()

        kwargs = {
            'model': self.model,
            'messages': list(messages),
            'max_tokens': max_tokens,
        }
        # 思考模式下 DeepSeek 会静默忽略 temperature，传了也不报错；非思考模式下才生效。
        if temperature is not None:
            kwargs['temperature'] = temperature
        extra_body = self._thinking_extra_body(thinking_level)
        if extra_body:
            kwargs['extra_body'] = extra_body
        if response_format:
            kwargs['response_format'] = response_format
        if tools:
            kwargs['tools'] = tools
            kwargs['tool_choice'] = tool_choice or 'auto'

        try:
            response = self._create_completion(kwargs)
            choice = response.choices[0]
            msg = choice.message
            text = (msg.content or '').strip()
            usage = response.usage
            cost = self._calculate_cost(usage.prompt_tokens, usage.completion_tokens)
            logger.info(f"{self.PROVIDER_NAME} chat_messages ({len(messages)} msgs, "
                        f"{len(text)} chars), tokens: {usage.total_tokens}, "
                        f"cost: {self.CURRENCY_SYMBOL}{cost:.6f}")
            result = {
                'text': text,
                'finish_reason': getattr(choice, 'finish_reason', None) or '',
                **self._usage_dict(usage, cost),
            }
            prompt_details = getattr(usage, 'prompt_tokens_details', None)
            cached_tokens = getattr(prompt_details, 'cached_tokens', None) if prompt_details else None
            completion_details = getattr(usage, 'completion_tokens_details', None)
            reasoning_tokens = getattr(completion_details, 'reasoning_tokens', None) if completion_details else None
            if cached_tokens is not None:
                result['cached_tokens'] = cached_tokens
            if reasoning_tokens is not None:
                result['reasoning_tokens'] = reasoning_tokens
            tool_calls = []
            for tc in (getattr(msg, 'tool_calls', None) or []):
                fn = getattr(tc, 'function', None)
                tool_calls.append({
                    'id': getattr(tc, 'id', '') or '',
                    'type': 'function',
                    'function': {
                        'name': getattr(fn, 'name', '') or '',
                        'arguments': getattr(fn, 'arguments', '') or '{}',
                    },
                })
            if tool_calls:
                result['tool_calls'] = tool_calls
            reasoning_content = getattr(msg, 'reasoning_content', None)
            if reasoning_content:
                result['reasoning_content'] = reasoning_content
            return result
        except Exception as e:
            logger.error(f"{self.PROVIDER_NAME} chat_messages error: {str(e)}")
            raise

    def chat_messages_stream(self, messages: List[Dict], temperature: float = 0.9,
                             max_tokens: int = 2000, thinking_level: str = 'default',
                             tools: Optional[List[Dict]] = None,
                             tool_choice: Optional[str] = None):
        """流式多轮对话生成器：产出 delta 与最后的 done（带 usage 与 finish_reason）。"""
        if not self.client:
            self._init_client()
        kwargs = {
            'model': self.model,
            'messages': list(messages),
            'max_tokens': max_tokens,
            'stream': True,
            'stream_options': {'include_usage': True},
        }
        if temperature is not None:
            kwargs['temperature'] = temperature
        extra_body = self._thinking_extra_body(thinking_level)
        if extra_body:
            kwargs['extra_body'] = extra_body
        if tools:
            kwargs['tools'] = tools
            kwargs['tool_choice'] = tool_choice or 'auto'
        try:
            stream = self._create_completion(kwargs)
        except Exception as exc:
            if 'stream_options' not in str(exc).lower():
                raise
            kwargs.pop('stream_options', None)
            stream = self._create_completion(kwargs)

        usage = None
        finish_reason = ''
        tool_calls_acc = {}
        for chunk in stream:
            chunk_usage = getattr(chunk, 'usage', None)
            if chunk_usage is not None:
                usage = chunk_usage
            choices = getattr(chunk, 'choices', None) or []
            if not choices:
                continue
            choice = choices[0]
            if getattr(choice, 'finish_reason', None):
                finish_reason = choice.finish_reason
            delta = getattr(choice, 'delta', None)
            content = getattr(delta, 'content', None) if delta else None
            if content:
                yield {'type': 'delta', 'text': content}
            for tc in (getattr(delta, 'tool_calls', None) or []) if delta else []:
                idx = getattr(tc, 'index', 0) or 0
                slot = tool_calls_acc.setdefault(idx, {
                    'id': '', 'type': 'function',
                    'function': {'name': '', 'arguments': ''},
                })
                if getattr(tc, 'id', None):
                    slot['id'] = tc.id
                fn = getattr(tc, 'function', None)
                if fn is not None:
                    if getattr(fn, 'name', None):
                        slot['function']['name'] += fn.name
                    if getattr(fn, 'arguments', None):
                        slot['function']['arguments'] += fn.arguments

        usage_dict = {'model': self.model, 'currency': self.CURRENCY}
        if usage is not None and getattr(usage, 'prompt_tokens', None) is not None:
            cost = self._calculate_cost(usage.prompt_tokens, usage.completion_tokens or 0)
            usage_dict.update(self._usage_dict(usage, cost))
            details = getattr(usage, 'prompt_tokens_details', None)
            if details and getattr(details, 'cached_tokens', None) is not None:
                usage_dict['cached_tokens'] = details.cached_tokens
            completion_details = getattr(usage, 'completion_tokens_details', None)
            if completion_details and getattr(completion_details, 'reasoning_tokens', None) is not None:
                usage_dict['reasoning_tokens'] = completion_details.reasoning_tokens
        done_ev = {'type': 'done', 'usage': usage_dict, 'finish_reason': finish_reason}
        if tool_calls_acc:
            done_ev['tool_calls'] = [
                tool_calls_acc[k] for k in sorted(tool_calls_acc.keys())
            ]
        yield done_ev

    def _calculate_cost(self, input_tokens: int, output_tokens: int) -> float:
        """按定价表估算调用成本（币种见 CURRENCY）"""
        pricing = self.COST_PER_1K_TOKENS.get(self.model, self.DEFAULT_PRICING)
        return (input_tokens / 1000) * pricing['input'] + (output_tokens / 1000) * pricing['output']

    def _usage_dict(self, usage, cost: float) -> Dict[str, any]:
        return {
            'tokens_used': usage.total_tokens,
            'input_tokens': usage.prompt_tokens,
            'output_tokens': usage.completion_tokens,
            'model': self.model,
            'cost': cost,
            'currency': self.CURRENCY,
        }

    def generate_text(
        self,
        prompt: str,
        system_prompt: str = None,
        temperature: float = 0.7,
        max_tokens: int = 2000,
        thinking_level: str = 'default',
        response_format: Optional[Dict] = None,
    ) -> Dict[str, any]:
        """通用自由文本生成；指定 response_format 时优先请求 JSON 模式，接口不支持则自动降级重试一次。"""
        if not self.client:
            self._init_client()

        try:
            try:
                text, usage = self._chat(
                    system_prompt or "你是一个乐于助人的中文写作助手。",
                    prompt, temperature=temperature, max_tokens=max_tokens,
                    thinking_level=thinking_level, response_format=response_format)
            except Exception as first_exc:
                if response_format and self._is_response_format_unsupported_error(first_exc):
                    logger.info('%s 接口不支持 response_format，降级普通文本重试: %s',
                                self.PROVIDER_NAME, first_exc)
                    text, usage = self._chat(
                        system_prompt or "你是一个乐于助人的中文写作助手。",
                        prompt, temperature=temperature, max_tokens=max_tokens,
                        thinking_level=thinking_level)
                else:
                    raise

            cost = self._calculate_cost(usage.prompt_tokens, usage.completion_tokens)

            logger.info(f"Generated text ({len(text)} chars), tokens: {usage.total_tokens}, "
                        f"cost: {self.CURRENCY_SYMBOL}{cost:.6f}")

            return {
                'text': text,
                **self._usage_dict(usage, cost),
            }

        except Exception as e:
            logger.error(f"{self.PROVIDER_NAME} text generation error: {str(e)}")
            raise

    def generate_tags(
        self,
        title: str,
        content: str,
        existing_tags: Optional[List[str]] = None,
        max_tags: int = 3
    ) -> Dict[str, any]:
        """生成文章标签"""
        if not self.client:
            self._init_client()

        prompt = self._build_prompt(title, content, existing_tags, max_tags)

        try:
            content_text, usage = self._chat(
                "你是一个专业的博客标签生成助手，擅长根据文章内容提取精准的标签。",
                prompt, temperature=0.7, max_tokens=100)

            tags = self._parse_tags_from_response(content_text)
            cost = self._calculate_cost(usage.prompt_tokens, usage.completion_tokens)

            logger.info(f"Generated tags: {tags}, tokens: {usage.total_tokens}, "
                        f"cost: {self.CURRENCY_SYMBOL}{cost:.6f}")

            return {
                'tags': tags,
                **self._usage_dict(usage, cost),
                'raw_response': content_text,
            }

        except Exception as e:
            logger.error(f"{self.PROVIDER_NAME} API error: {str(e)}")
            raise

    def test_connection(self) -> bool:
        """测试 API 连通性"""
        try:
            if not self.client:
                self._init_client()

            self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": "Hello"}],
                max_tokens=5
            )
            return True
        except Exception as e:
            logger.error(f"{self.PROVIDER_NAME} connection test failed: {str(e)}")
            return False

    def generate_summary(
        self,
        title: str,
        content: str,
        max_length: int = 200
    ) -> Dict[str, any]:
        """生成文章摘要"""
        if not self.client:
            self._init_client()

        from backend.utils.text import strip_html_tags
        clean_body = strip_html_tags(content)[:12000]
        prompt = f"""请为以下文章生成一个简洁的摘要（{max_length}字以内）：

标题：{title}

内容：
{clean_body}

要求：
1. 摘要应该突出文章的核心观点和价值
2. 语言简洁明了，吸引读者
3. 保持客观中立的语气
4. 直接返回摘要文本，不要其他内容
"""

        try:
            summary, usage = self._chat(
                "你是一个专业的文章摘要生成助手，擅长提取文章核心内容。",
                prompt, temperature=0.5, max_tokens=300)

            cost = self._calculate_cost(usage.prompt_tokens, usage.completion_tokens)

            logger.info(f"Generated summary ({len(summary)} chars), tokens: {usage.total_tokens}, "
                        f"cost: {self.CURRENCY_SYMBOL}{cost:.6f}")

            return {
                'summary': summary,
                **self._usage_dict(usage, cost),
            }

        except Exception as e:
            logger.error(f"{self.PROVIDER_NAME} summary generation error: {str(e)}")
            raise

    def recommend_related_posts(
        self,
        current_post_id: int,
        title: str,
        content: str,
        all_posts: List[Dict],
        max_recommendations: int = 3
    ) -> Dict[str, any]:
        """推荐相关文章"""
        if not self.client:
            self._init_client()

        candidates = [
            {"id": p["id"], "title": p["title"]}
            for p in all_posts
            if p["id"] != current_post_id
        ]

        if not candidates:
            return {
                'recommendations': [],
                'tokens_used': 0,
                'model': self.model
            }

        candidates_text = "\n".join([
            f"- ID {c['id']}: {c['title']}"
            for c in candidates[:30]  # Limit to 30 pre-ranked candidates
        ])

        prompt = f"""根据当前文章，从以下候选文章中选择{max_recommendations}篇最相关的文章。

当前文章：
标题：{title}
内容摘要：{content[:500]}

候选文章：
{candidates_text}

要求：
1. 选择与当前文章主题最相关的文章
2. 可以基于技术栈、主题、领域等关联性
3. 以JSON格式返回，格式如：{{"recommendations": [1, 5, 8]}}
4. 只返回ID数字列表，不要其他内容
"""

        try:
            response_text, usage = self._chat(
                "你是一个专业的内容推荐助手，擅长识别文章之间的关联性。",
                prompt, temperature=0.3, max_tokens=100)

            cost = self._calculate_cost(usage.prompt_tokens, usage.completion_tokens)

            # Parse response
            try:
                data = json.loads(response_text)
                recommendations = data.get('recommendations', [])
            except json.JSONDecodeError:
                # Try to extract list of numbers
                numbers = re.findall(r'\d+', response_text)
                recommendations = [int(n) for n in numbers[:max_recommendations]]

            # Validate recommendations and create full post info
            valid_ids = {c["id"]: c for c in candidates}
            recommendations = [
                {
                    'id': r,
                    'title': valid_ids[r]['title'],
                    'url': f'/post/{r}'
                }
                for r in recommendations
                if r in valid_ids
            ][:max_recommendations]

            logger.info(f"Generated {len(recommendations)} recommendations, tokens: {usage.total_tokens}, "
                        f"cost: {self.CURRENCY_SYMBOL}{cost:.6f}")

            return {
                'recommendations': recommendations,
                **self._usage_dict(usage, cost),
            }

        except Exception as e:
            logger.error(f"{self.PROVIDER_NAME} recommendation error: {str(e)}")
            raise

    def continue_writing(
        self,
        title: str,
        content: str,
        continuation_length: int = 500,
        author_context: str = ''
    ) -> Dict[str, any]:
        """续写文章（使用正文清洗后的末尾约 8000 字作为上下文，避免 1000 字窗口断章取义）"""
        if not self.client:
            self._init_client()

        from backend.utils.text import strip_html_tags
        clean_text = strip_html_tags(content)
        context = clean_text[-8000:] if len(clean_text) > 8000 else clean_text
        author_block = (
            f"\n作者背景与历史观点参考（仅供把握语气与观点连续性，不要照搬标签或硬塞进正文）：\n{author_context[:2500]}\n"
            if author_context else ''
        )

        prompt = f"""请续写以下文章，保持相同的风格和主题。

标题：{title}
{author_block}
当前内容末尾：
{context}

要求：
1. 保持与原文相同的写作风格和语气
2. 延续当前的主题思路
3. 续写内容约{continuation_length}字
4. 不要重复已有的内容
5. 保持内容的连贯性和逻辑性
6. 直接返回续写内容，不要开头说明
"""

        try:
            continuation, usage = self._chat(
                "你是一个专业的内容创作者，擅长续写文章并保持风格一致。",
                prompt, temperature=0.8, max_tokens=800)

            cost = self._calculate_cost(usage.prompt_tokens, usage.completion_tokens)

            logger.info(f"Generated continuation ({len(continuation)} chars), tokens: {usage.total_tokens}, "
                        f"cost: {self.CURRENCY_SYMBOL}{cost:.6f}")

            return {
                'continuation': continuation,
                **self._usage_dict(usage, cost),
            }

        except Exception as e:
            logger.error(f"{self.PROVIDER_NAME} continuation error: {str(e)}")
            raise
