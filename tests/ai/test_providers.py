"""AI Provider 基类与 TagGenerator 工厂测试。

用假客户端替代真实 HTTP 调用，覆盖提示词构造、标签解析、成本估算、
推荐过滤，以及工厂/包装函数的启用开关与错误传播。
"""

from types import SimpleNamespace

import pytest

from backend.ai_services.base import BaseLLMProvider
from backend.ai_services.dashscope_provider import DashscopeProvider
from backend.ai_services.openai_compatible import OpenAICompatibleProvider
from backend.ai_services.tag_generator import TagGenerator


class DummyProvider(BaseLLMProvider):
    """只用于测试基类共同逻辑的最小实现。"""

    def generate_tags(self, *args, **kwargs):
        return {}

    def test_connection(self):
        return True

    def generate_summary(self, *args, **kwargs):
        return {}

    def recommend_related_posts(self, *args, **kwargs):
        return {}

    def continue_writing(self, *args, **kwargs):
        return {}


def _usage(prompt=1000, completion=500):
    return SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=prompt + completion,
    )


class FakeCompletions:
    def __init__(self, text='结果', usage=None, error=None):
        self.text = text
        self.usage = usage or _usage()
        self.error = error
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.text))],
            usage=self.usage,
        )


def _provider(text='结果', usage=None, error=None, **kwargs):
    provider = DashscopeProvider('sk-test-key', **kwargs)
    completions = FakeCompletions(text=text, usage=usage, error=error)
    provider.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return provider, completions


class TestBasePrompt:

    def test_prompt_contains_title_and_truncated_content(self):
        provider = DummyProvider('key', 'model')

        prompt = provider._build_prompt('标题', 'x' * 600, max_tags=5)

        assert '标题' in prompt
        assert '生成5个最相关的标签' in prompt
        assert 'x' * 500 in prompt
        assert 'x' * 501 not in prompt

    def test_existing_tags_are_mentioned(self):
        provider = DummyProvider('key', 'model')

        prompt = provider._build_prompt('标题', 'content', ['python', 'flask'])

        assert '当前标签：python, flask' in prompt

    def test_no_existing_tags_section_by_default(self):
        provider = DummyProvider('key', 'model')

        assert '当前标签' not in provider._build_prompt('标题', 'content')


class TestTagParsing:

    def setup_method(self):
        self.provider = DummyProvider('key', 'model')

    def test_direct_json_object(self):
        assert self.provider._parse_tags_from_response('{"tags": ["a", "b"]}') == ['a', 'b']

    def test_json_embedded_in_text(self):
        text = '结果是：{"tags": ["Python", "Flask"]} 希望有帮助'

        assert self.provider._parse_tags_from_response(text) == ['Python', 'Flask']

    def test_json_list(self):
        assert self.provider._parse_tags_from_response('["alpha", "beta"]') == ['alpha', 'beta']

    def test_plain_quoted_words_fallback(self):
        assert self.provider._parse_tags_from_response('推荐："数据库" "索引" "优化"') == ['数据库', '索引', '优化']

    @pytest.mark.parametrize('text', ['', 'no tags here', '{}'])
    def test_unparseable_response_returns_uncategorized(self, text):
        assert self.provider._parse_tags_from_response(text) == ['未分类']

    def test_dict_without_tags_key_falls_through(self):
        assert self.provider._parse_tags_from_response('{"foo": ["a"]}') == ['a']


class TestOpenAICompatibleGeneration:

    def test_generate_tags_returns_tags_cost_and_raw(self):
        provider, completions = _provider('{"tags": ["python", "flask"]}')

        result = provider.generate_tags('标题', '正文', max_tags=2)

        assert result['tags'] == ['python', 'flask']
        assert result['raw_response'] == '{"tags": ["python", "flask"]}'
        assert result['tokens_used'] == 1500
        assert result['input_tokens'] == 1000
        assert result['output_tokens'] == 500
        assert result['model'] == 'qwen-turbo'
        assert result['currency'] == 'CNY'
        assert result['cost'] == pytest.approx(0.0003 + 0.0003)
        call = completions.calls[0]
        assert call['model'] == 'qwen-turbo'
        assert call['max_tokens'] == 100
        assert call['messages'][0]['role'] == 'system'

    def test_generate_tags_propagates_api_error(self):
        provider, _ = _provider(error=RuntimeError('quota exceeded'))

        with pytest.raises(RuntimeError, match='quota exceeded'):
            provider.generate_tags('标题', '正文')

    def test_generate_text_uses_default_system_prompt(self):
        provider, completions = _provider('一段文字')

        result = provider.generate_text('写点什么')

        assert result['text'] == '一段文字'
        assert '乐于助人' in completions.calls[0]['messages'][0]['content']

    def test_generate_summary_returns_summary(self):
        provider, _ = _provider('这是摘要')

        result = provider.generate_summary('标题', '内容')

        assert result['summary'] == '这是摘要'
        assert result['tokens_used'] == 1500

    def test_continue_writing_uses_tail_of_content(self):
        provider, completions = _provider('续写内容')
        content = '开头标记' + 'm' * 9000 + '结尾标记'

        result = provider.continue_writing('标题', content)

        prompt = completions.calls[0]['messages'][1]['content']
        assert result['continuation'] == '续写内容'
        assert '结尾标记' in prompt
        assert '开头标记' not in prompt

    def test_recommend_related_posts_returns_valid_candidates(self):
        provider, _ = _provider('{"recommendations": [2, 3, 99]}')
        posts = [
            {'id': 1, 'title': 'Current'},
            {'id': 2, 'title': 'Second'},
            {'id': 3, 'title': 'Third'},
        ]

        result = provider.recommend_related_posts(1, '标题', '内容', posts)

        assert [item['id'] for item in result['recommendations']] == [2, 3]
        assert result['recommendations'][0]['url'] == '/post/2'
        assert result['recommendations'][0]['title'] == 'Second'

    def test_recommendation_parses_plain_numbers(self):
        provider, _ = _provider('我推荐 2 和 3')

        result = provider.recommend_related_posts(
            1, '标题', '内容', [{'id': 2, 'title': 'Second'}, {'id': 3, 'title': 'Third'}]
        )

        assert [item['id'] for item in result['recommendations']] == [2, 3]

    def test_recommendations_are_limited(self):
        provider, _ = _provider('{"recommendations": [2, 3, 4]}')
        posts = [{'id': i, 'title': f'P{i}'} for i in (1, 2, 3, 4)]

        result = provider.recommend_related_posts(1, '标题', '内容', posts, max_recommendations=2)

        assert [item['id'] for item in result['recommendations']] == [2, 3]

    def test_no_candidates_skips_api_call(self):
        provider, completions = _provider('{"recommendations": []}')

        result = provider.recommend_related_posts(1, '标题', '内容', [{'id': 1, 'title': 'Only'}])

        assert result == {'recommendations': [], 'tokens_used': 0, 'model': 'qwen-turbo'}
        assert completions.calls == []

    def test_test_connection_success_and_failure(self):
        ok_provider, _ = _provider('pong')
        broken_provider, _ = _provider(error=RuntimeError('bad key'))

        assert ok_provider.test_connection() is True
        assert broken_provider.test_connection() is False

    def test_cost_uses_explicit_pricing_override(self):
        provider, _ = _provider('你好', usage=_usage(2000, 1000),
                                pricing={'input': 1, 'output': 2}, currency='USD')

        assert provider._calculate_cost(2000, 1000) == pytest.approx(4.0)
        assert provider._usage_dict(_usage(), 4.0)['currency'] == 'USD'

    def test_unknown_model_falls_back_to_default_pricing(self):
        provider, _ = _provider('你好', model='custom-model')

        assert provider._calculate_cost(1000, 1000) == pytest.approx(0.0009)

    def test_temperature_restricted_model_retries_with_one_and_remembers(self):
        from backend.ai_services import openai_compatible

        openai_compatible._TEMPERATURE_FIXED_MODELS.clear()
        provider = DashscopeProvider('sk-test-key')

        class TempRestrictedCompletions:
            def __init__(self):
                self.calls = []

            def create(self, **kwargs):
                self.calls.append(kwargs)
                if kwargs.get('temperature') != 1:
                    raise ValueError(
                        "Error code: 400 - {'error': {'code': 'InvalidParameter', "
                        "'message': '`temperature` only 1 is allowed for this model'}}"
                    )
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content='ok'))],
                    usage=_usage(),
                )

        completions = TempRestrictedCompletions()
        provider.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))

        result = provider.generate_text('你好', temperature=0.2)
        assert result['text'] == 'ok'
        assert [call['temperature'] for call in completions.calls] == [0.2, 1]

        # 已记住该模型，后续调用直接使用 temperature=1，不再先报错
        provider.generate_text('再来一次', temperature=0.7)
        assert completions.calls[-1]['temperature'] == 1
        assert len(completions.calls) == 3
        openai_compatible._TEMPERATURE_FIXED_MODELS.clear()

    def test_fixed_temperature_model_overrides_scene_temperature(self):
        provider = DashscopeProvider('sk-test-key', model='kimi-k3.2-flash', fixed_temperature=1)
        completions = FakeCompletions(text='ok')
        provider.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))

        provider.generate_text('你好', temperature=0.2)
        provider.generate_summary('标题', '正文')

        assert [call['temperature'] for call in completions.calls] == [1, 1]

    def test_follow_scene_model_keeps_scene_temperature(self):
        provider, completions = _provider('ok')

        provider.generate_text('你好', temperature=0.2)

        assert completions.calls[-1]['temperature'] == 0.2

    def test_set_model_refreshes_fixed_temperature_from_catalog(self, monkeypatch):
        from backend.models import ai_catalog

        monkeypatch.setattr(ai_catalog, 'resolve_model', lambda slug, model: {'temperature': 1})
        provider, _ = _provider('ok')
        provider.catalog_provider_slug = 'dashscope'

        provider.set_model('kimi-k3.2-flash')

        assert provider.model == 'kimi-k3.2-flash'
        assert provider.fixed_temperature == 1

    def test_generate_text_does_not_downgrade_response_format_on_unrelated_400(self):
        provider, completions = _provider(error=ValueError(
            "Error code: 400 - {'error': {'code': 'InvalidParameter', 'message': 'bad param'}}"
        ))

        with pytest.raises(ValueError, match='bad param'):
            provider.generate_text('你好', response_format={'type': 'json_object'})
        assert len(completions.calls) == 1


class TestClientInitialization:

    def test_empty_api_key_is_rejected(self):
        with pytest.raises(ValueError, match='密钥不能为空'):
            DashscopeProvider('')

    def test_bad_prefix_and_model_only_warn(self, caplog):
        provider = DashscopeProvider('bad-prefix', model='unknown-model')

        assert provider.client is not None
        assert "doesn't start with 'sk-'" in caplog.text
        assert 'may not be valid' in caplog.text

    def test_allow_any_model_suppresses_model_warning(self, caplog):
        DashscopeProvider('sk-x', model='anything', allow_any_model=True)

        assert 'may not be valid' not in caplog.text

    def test_base_url_override_strips_trailing_slash(self):
        provider = DashscopeProvider('sk-x', base_url='https://example.com/v1/')

        assert provider.BASE_URL == 'https://example.com/v1'


class TestTagGeneratorFactory:

    def test_catalog_provider_drives_class_and_model(self, monkeypatch):
        catalog = {
            'driver': 'openai_compatible',
            'default_model': 'moonshot-v1-8k',
            'base_url': 'https://api.moonshot.cn/v1',
            'currency': 'CNY',
            'currency_symbol': '¥',
            'model_details': [
                {'model_id': 'moonshot-v1-8k', 'input_price': 0.01, 'output_price': 0.02},
            ],
        }
        monkeypatch.setattr(TagGenerator, '_catalog_provider', classmethod(lambda cls, name: catalog))

        provider = TagGenerator.create_provider('moonshot', 'sk-test')

        assert isinstance(provider, OpenAICompatibleProvider)
        assert provider.model == 'moonshot-v1-8k'
        assert provider.BASE_URL == 'https://api.moonshot.cn/v1'
        assert provider.COST_PER_1K_TOKENS['moonshot-v1-8k'] == {'input': 0.01, 'output': 0.02}

    def test_catalog_model_fixed_temperature_is_applied(self, monkeypatch):
        catalog = {
            'driver': 'dashscope',
            'default_model': 'kimi-k3.2-flash',
            'currency': 'CNY',
            'currency_symbol': '¥',
            'model_details': [
                {'model_id': 'kimi-k3.2-flash', 'temperature': 1},
            ],
        }
        monkeypatch.setattr(TagGenerator, '_catalog_provider', classmethod(lambda cls, name: catalog))

        provider = TagGenerator.create_provider('dashscope', 'sk-test')

        assert provider.fixed_temperature == 1
        assert provider.catalog_provider_slug == 'dashscope'

    def test_catalog_provider_without_model_raises(self, monkeypatch):
        monkeypatch.setattr(TagGenerator, '_catalog_provider', classmethod(
            lambda cls, name: {'driver': 'openai_compatible', 'default_model': None}
        ))

        with pytest.raises(ValueError, match='未配置可用模型'):
            TagGenerator.create_provider('mystery', 'sk-test')

    def test_catalog_requires_base_url_uses_argument(self, monkeypatch):
        from backend.ai_services import url_guard
        monkeypatch.setattr(
            url_guard.socket, 'getaddrinfo',
            lambda *a, **k: [(2, 1, 6, '', ('93.184.216.34', 443))],
        )
        monkeypatch.setattr(TagGenerator, '_catalog_provider', classmethod(lambda cls, name: {
            'driver': 'openai_compatible',
            'default_model': 'gpt-4o-mini',
            'requires_base_url': True,
        }))

        provider = TagGenerator.create_provider(
            'custom', 'sk-test', model='gpt-4o-mini', base_url='https://proxy.example.com/v1'
        )

        assert provider.BASE_URL == 'https://proxy.example.com/v1'

    def test_unsupported_driver_raises(self, monkeypatch):
        monkeypatch.setattr(TagGenerator, '_catalog_provider', classmethod(
            lambda cls, name: {'driver': 'not-a-driver', 'default_model': 'x'}
        ))

        with pytest.raises(ValueError, match='Unsupported provider driver'):
            TagGenerator.create_provider('weird', 'sk-test')

    def test_fallback_without_catalog_rejects_unknown_provider(self, monkeypatch):
        monkeypatch.setattr(TagGenerator, '_catalog_provider', classmethod(lambda cls, name: None))

        with pytest.raises(ValueError, match='Unsupported provider'):
            TagGenerator.create_provider('nope', 'sk-test')

    def test_fallback_builds_builtin_provider(self, monkeypatch):
        monkeypatch.setattr(TagGenerator, '_catalog_provider', classmethod(lambda cls, name: None))

        provider = TagGenerator.create_provider('dashscope', 'sk-test')

        assert isinstance(provider, DashscopeProvider)
        assert provider.model == DashscopeProvider.DEFAULT_MODEL


class FakeProvider:
    def __init__(self, result=None, error=None, connection=True):
        self.result = result if result is not None else {}
        self.error = error
        self.connection = connection
        self.calls = []

    def _record(self, name, **kwargs):
        self.calls.append((name, kwargs))
        if self.error:
            raise self.error
        return self.result

    def generate_tags(self, **kwargs):
        return self._record('generate_tags', **kwargs)

    def generate_summary(self, **kwargs):
        return self._record('generate_summary', **kwargs)

    def recommend_related_posts(self, **kwargs):
        return self._record('recommend_related_posts', **kwargs)

    def continue_writing(self, **kwargs):
        return self._record('continue_writing', **kwargs)

    def test_connection(self):
        return self.connection


ENABLED_CONFIG = {
    'ai_tag_generation_enabled': True,
    'ai_provider': 'dashscope',
    'ai_api_key': 'sk-test',
    'ai_model': 'qwen-turbo',
}


class TestTagGeneratorWrappers:

    def test_disabled_returns_none_for_all_wrappers(self):
        disabled = {'ai_tag_generation_enabled': False}

        assert TagGenerator.generate_for_post('t', 'c', disabled) is None
        assert TagGenerator.generate_summary('t', 'c', disabled) is None
        assert TagGenerator.recommend_related_posts(1, 't', 'c', [], disabled) is None
        assert TagGenerator.continue_writing('t', 'c', disabled) is None

    @pytest.mark.parametrize('wrapper', [
        lambda cfg: TagGenerator.generate_for_post('t', 'c', cfg),
        lambda cfg: TagGenerator.generate_summary('t', 'c', cfg),
        lambda cfg: TagGenerator.recommend_related_posts(1, 't', 'c', [], cfg),
        lambda cfg: TagGenerator.continue_writing('t', 'c', cfg),
    ])
    def test_missing_api_key_raises(self, wrapper):
        with pytest.raises(ValueError, match='API密钥未配置'):
            wrapper({'ai_tag_generation_enabled': True})

    def test_generate_for_post_delegates(self, monkeypatch):
        fake = FakeProvider({'tags': ['a'], 'tokens_used': 1})
        monkeypatch.setattr(TagGenerator, 'create_provider', classmethod(lambda cls, *a, **k: fake))

        result = TagGenerator.generate_for_post('标题', '正文', ENABLED_CONFIG,
                                                existing_tags=['old'], max_tags=2)

        assert result['tags'] == ['a']
        name, kwargs = fake.calls[0]
        assert name == 'generate_tags'
        assert kwargs == {
            'title': '标题', 'content': '正文', 'existing_tags': ['old'], 'max_tags': 2,
        }

    def test_generate_summary_delegates(self, monkeypatch):
        fake = FakeProvider({'summary': 's'})
        monkeypatch.setattr(TagGenerator, 'create_provider', classmethod(lambda cls, *a, **k: fake))

        assert TagGenerator.generate_summary('t', 'c', ENABLED_CONFIG, max_length=50) == {'summary': 's'}
        assert fake.calls[0][1] == {'title': 't', 'content': 'c', 'max_length': 50}

    def test_recommend_related_posts_delegates(self, monkeypatch):
        fake = FakeProvider({'recommendations': []})
        monkeypatch.setattr(TagGenerator, 'create_provider', classmethod(lambda cls, *a, **k: fake))

        TagGenerator.recommend_related_posts(1, 't', 'c', [{'id': 2, 'title': 'x'}],
                                             ENABLED_CONFIG, max_recommendations=1)

        assert fake.calls[0][1]['current_post_id'] == 1
        assert fake.calls[0][1]['max_recommendations'] == 1

    def test_continue_writing_delegates(self, monkeypatch):
        fake = FakeProvider({'continuation': 'more'})
        monkeypatch.setattr(TagGenerator, 'create_provider', classmethod(lambda cls, *a, **k: fake))

        assert TagGenerator.continue_writing('t', 'c', ENABLED_CONFIG,
                                             continuation_length=100) == {'continuation': 'more'}
        assert fake.calls[0][1]['continuation_length'] == 100

    def test_provider_error_propagates(self, monkeypatch):
        fake = FakeProvider(error=RuntimeError('upstream down'))
        monkeypatch.setattr(TagGenerator, 'create_provider', classmethod(lambda cls, *a, **k: fake))

        with pytest.raises(RuntimeError, match='upstream down'):
            TagGenerator.generate_for_post('t', 'c', ENABLED_CONFIG)


class TestTagGeneratorUserConfig:

    def test_disabled_config_is_ok(self):
        assert TagGenerator.test_user_config({'ai_tag_generation_enabled': False}) == {
            'success': True, 'message': 'AI功能已禁用',
        }

    def test_missing_key_reports_failure(self):
        result = TagGenerator.test_user_config({'ai_tag_generation_enabled': True})

        assert result['success'] is False
        assert '未配置API密钥' in result['message']

    def test_connection_success(self, monkeypatch):
        monkeypatch.setattr(TagGenerator, 'create_provider', classmethod(
            lambda cls, *a, **k: FakeProvider(connection=True)
        ))

        result = TagGenerator.test_user_config(ENABLED_CONFIG)

        assert result['success'] is True
        assert '连接成功' in result['message']

    def test_connection_failure(self, monkeypatch):
        monkeypatch.setattr(TagGenerator, 'create_provider', classmethod(
            lambda cls, *a, **k: FakeProvider(connection=False)
        ))

        result = TagGenerator.test_user_config(ENABLED_CONFIG)

        assert result['success'] is False
        assert '连接测试失败' in result['message']

    def test_provider_creation_error_is_reported(self, monkeypatch):
        def _boom(*args, **kwargs):
            raise ValueError('bad config')

        monkeypatch.setattr(TagGenerator, 'create_provider', classmethod(_boom))

        result = TagGenerator.test_user_config(ENABLED_CONFIG)

        assert result['success'] is False
        assert 'bad config' in result['message']


class TestSupportedProviders:

    def test_uses_catalog_when_available(self, monkeypatch):
        monkeypatch.setattr(
            'backend.models.ai_catalog.get_catalog',
            lambda include_disabled=False: [{'slug': 'from-db'}],
        )

        assert TagGenerator.get_supported_providers() == [{'slug': 'from-db'}]

    def test_falls_back_to_default_catalog(self, monkeypatch):
        def _boom(include_disabled=False):
            raise RuntimeError('db unavailable')

        monkeypatch.setattr('backend.models.ai_catalog.get_catalog', _boom)

        providers = TagGenerator.get_supported_providers()

        assert providers
        assert all('default_model' in provider for provider in providers)
        assert all('currency_symbol' in provider for provider in providers)


class TestGlmThinkingMapping:

    @staticmethod
    def _provider(model, base_url='https://open.bigmodel.cn/api/paas/v4'):
        prov = OpenAICompatibleProvider.__new__(OpenAICompatibleProvider)
        prov.model = model
        prov.BASE_URL = base_url
        return prov

    def test_glm54_off_and_low_never_disable_forced_thinking(self):
        p = self._provider('glm-5.4')
        for level in ('off', 'low'):
            body = p._thinking_extra_body(level)
            assert body == {'thinking': {'type': 'enabled'}, 'reasoning_effort': 'low'}

    def test_glm52_can_disable_and_older_glm_skips_effort(self):
        p52 = self._provider('glm-5.2')
        assert p52._thinking_extra_body('off') == {'thinking': {'type': 'disabled'}}
        assert p52._thinking_extra_body('low')['reasoning_effort'] == 'low'

        p46 = self._provider('glm-4.6')
        assert p46._thinking_extra_body('off') == {'thinking': {'type': 'disabled'}}
        assert p46._thinking_extra_body('low') == {'thinking': {'type': 'enabled'}}

    def test_glm47_forced_thinking_and_dashscope_glm_payload(self):
        p47 = self._provider('glm-4.7-flash')
        assert p47._thinking_extra_body('off') == {
            'thinking': {'type': 'enabled'}, 'reasoning_effort': 'low',
        }

        ds_glm = self._provider('ZHIPU/GLM-5.4', base_url='https://dashscope.aliyuncs.com/compatible-mode/v1')
        assert ds_glm._thinking_extra_body('off') == {
            'enable_thinking': True, 'reasoning_effort': 'low',
        }

    def test_custom_bigmodel_base_url_recognizes_glm_without_model_name(self):
        p = self._provider('my-glm-alias', base_url='https://open.bigmodel.cn/api/coding/paas/v4')
        assert 'thinking' in p._thinking_extra_body('low')


class TestUserBaseUrlOverride:
    """P1-1 回归：用户显式填写的 Base URL 对内置供应商也必须生效，且经过 SSRF 校验。"""

    def test_builtin_deepseek_and_dashscope_honor_user_base_url(self, monkeypatch):
        from backend.ai_services import url_guard
        monkeypatch.setattr(
            url_guard.socket, 'getaddrinfo',
            lambda *a, **k: [(2, 1, 6, '', ('93.184.216.34', 443))],
        )
        for slug, driver in (('deepseek', 'deepseek'), ('dashscope', 'dashscope')):
            monkeypatch.setattr(TagGenerator, '_catalog_provider', classmethod(lambda cls, name, d=driver: {
                'driver': d,
                'default_model': 'deepseek-flash' if d == 'deepseek' else 'qwen-turbo',
                'requires_base_url': False,
                'base_url': 'https://api.official.example/v1',
            }))
            provider = TagGenerator.create_provider(
                slug, 'sk-test', base_url='  https://proxy.example.com/v1/  '
            )
            assert provider.BASE_URL == 'https://proxy.example.com/v1'
            assert str(provider.client.base_url).rstrip('/') == 'https://proxy.example.com/v1'

    def test_blank_user_base_url_falls_back_to_catalog_default(self, monkeypatch):
        monkeypatch.setattr(TagGenerator, '_catalog_provider', classmethod(lambda cls, name: {
            'driver': 'deepseek',
            'default_model': 'deepseek-flash',
            'requires_base_url': False,
            'base_url': 'https://api.deepseek.com',
        }))
        for blank in (None, '', '   '):
            provider = TagGenerator.create_provider('deepseek', 'sk-test', base_url=blank)
            assert provider.BASE_URL == 'https://api.deepseek.com'

    def test_user_base_url_override_rejects_ssrf_targets(self, monkeypatch):
        from backend.ai_services.url_guard import UnsafeBaseUrlError
        monkeypatch.delenv('AI_ALLOW_PRIVATE_BASE_URLS', raising=False)
        monkeypatch.setattr(TagGenerator, '_catalog_provider', classmethod(lambda cls, name: {
            'driver': 'deepseek',
            'default_model': 'deepseek-flash',
            'requires_base_url': False,
            'base_url': 'https://api.deepseek.com',
        }))
        for bad_url in ('http://127.0.0.1:8080/v1', 'http://169.254.169.254/latest', 'file:///etc/passwd'):
            with pytest.raises(UnsafeBaseUrlError):
                TagGenerator.create_provider('deepseek', 'sk-test', base_url=bad_url)

    def test_fallback_without_catalog_also_honors_base_url(self, monkeypatch):
        from backend.ai_services import url_guard
        monkeypatch.setattr(
            url_guard.socket, 'getaddrinfo',
            lambda *a, **k: [(2, 1, 6, '', ('93.184.216.34', 443))],
        )
        monkeypatch.setattr(TagGenerator, '_catalog_provider', classmethod(lambda cls, name: None))
        provider = TagGenerator.create_provider(
            'deepseek', 'sk-test', base_url='https://proxy.example.com/v1'
        )
        assert provider.BASE_URL == 'https://proxy.example.com/v1'

    def test_test_user_config_sends_real_request_to_custom_base_url(self, monkeypatch):
        """端到端验证：内置 deepseek 配自定义地址后，HTTP 流量真实打到自定义服务器。"""
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length') or 0)
                body = self.rfile.read(length).decode('utf-8')
                received.append((self.path, json.loads(body or '{}')))
                payload = json.dumps({
                    'id': 'chatcmpl-mock1',
                    'object': 'chat.completion',
                    'created': 1700000000,
                    'model': 'deepseek-flash',
                    'choices': [{
                        'index': 0,
                        'message': {'role': 'assistant', 'content': 'OK'},
                        'finish_reason': 'stop',
                    }],
                    'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2},
                }).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        monkeypatch.setenv('AI_ALLOW_PRIVATE_BASE_URLS', 'true')

        try:
            cfg = {
                'ai_tag_generation_enabled': True,
                'ai_provider': 'deepseek',
                'ai_api_key': 'sk-mock-key',
                'ai_model': 'deepseek-flash',
                'ai_base_url': f'http://127.0.0.1:{port}/v1',
            }
            result = TagGenerator.test_user_config(cfg)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        assert result['success'] is True, result
        assert len(received) == 1
        assert received[0][0] == '/v1/chat/completions'
        assert received[0][1]['model'] == 'deepseek-flash'
