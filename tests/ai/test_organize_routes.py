"""内容整理 / 结构重排接口测试，以及共享的 ``_run_structured_prompt``。"""

import json
from types import SimpleNamespace

import pytest

from backend.models import get_ai_tag_history, update_user_ai_config

pytestmark = pytest.mark.integration

ENABLED_CONFIG = {
    'ai_tag_generation_enabled': True,
    'ai_provider': 'dashscope',
    'ai_model': 'qwen-turbo',
    'ai_api_key': 'sk-test',
}

CATEGORIES = [
    {'id': 1, 'name': '技术'},
    {'id': 2, 'name': '生活'},
]


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _enable_ai(user_id, **overrides):
    update_user_ai_config(user_id, {**ENABLED_CONFIG, **overrides})


def _ai_payload(**fields):
    return {
        'content': json.dumps(fields, ensure_ascii=False),
        'model': 'qwen-turbo',
        'tokens_used': 120,
        'input_tokens': 80,
        'output_tokens': 40,
    }


class TestRunStructuredPrompt:

    def _provider(self, content='结果', usage=None, client=True):
        create_calls = []

        def _create(**kwargs):
            create_calls.append(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                usage=usage or SimpleNamespace(
                    total_tokens=30, prompt_tokens=20, completion_tokens=10),
            )

        provider = SimpleNamespace(
            model='qwen-turbo',
            client=SimpleNamespace(chat=SimpleNamespace(
                completions=SimpleNamespace(create=_create))) if client else None,
        )
        if not client:
            init_calls = []

            def _init_client():
                init_calls.append(True)
                provider.client = SimpleNamespace(chat=SimpleNamespace(
                    completions=SimpleNamespace(create=_create)))

            provider._init_client = _init_client
            provider.init_calls = init_calls
        provider.calls = create_calls
        return provider

    def test_disabled_config_returns_none(self, monkeypatch):
        from backend.routes.ai import _run_structured_prompt

        monkeypatch.setattr(
            'backend.ai_services.structured_prompt.TagGenerator.create_provider',
            classmethod(lambda cls, *a, **k: pytest.fail('should not create provider')),
        )

        assert _run_structured_prompt(None, 's', 'u') is None
        assert _run_structured_prompt({'ai_tag_generation_enabled': False}, 's', 'u') is None

    def test_successful_prompt_maps_usage(self, monkeypatch):
        from backend.routes.ai import _run_structured_prompt

        provider = self._provider(content='  内容  ')
        monkeypatch.setattr('backend.ai_services.structured_prompt.TagGenerator.create_provider',
                            classmethod(lambda cls, *a, **k: provider))

        result = _run_structured_prompt(ENABLED_CONFIG, 'system', 'user',
                                        max_tokens=99, temperature=0.1)

        assert result == {
            'content': '内容',
            'model': 'qwen-turbo',
            'tokens_used': 30,
            'input_tokens': 20,
            'output_tokens': 10,
        }
        call = provider.calls[0]
        assert call['max_tokens'] == 99
        assert call['temperature'] == 0.1
        assert call['messages'][0] == {'role': 'system', 'content': 'system'}
        assert 'extra_body' not in call

    def test_extra_body_is_forwarded(self, monkeypatch):
        from backend.routes.ai import _run_structured_prompt

        provider = self._provider()
        monkeypatch.setattr('backend.ai_services.structured_prompt.TagGenerator.create_provider',
                            classmethod(lambda cls, *a, **k: provider))

        _run_structured_prompt(ENABLED_CONFIG, 's', 'u',
                               extra_body={'thinking': {'type': 'disabled'}})

        assert provider.calls[0]['extra_body'] == {'thinking': {'type': 'disabled'}}

    def test_client_is_initialized_when_missing(self, monkeypatch):
        from backend.routes.ai import _run_structured_prompt

        provider = self._provider(client=False)
        monkeypatch.setattr('backend.ai_services.structured_prompt.TagGenerator.create_provider',
                            classmethod(lambda cls, *a, **k: provider))

        result = _run_structured_prompt(ENABLED_CONFIG, 's', 'u')

        assert provider.init_calls == [True]
        assert result['content'] == '结果'


class TestOrganizeContent:

    def test_requires_login(self, client):
        assert client.post('/admin/ai/organize-content',
                           json={'content': 'x'}).status_code == 401

    def test_empty_content_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/organize-content', json={'content': '  '})

        assert response.status_code == 400

    def test_heuristic_fallback_when_ai_raises(
        self, client, test_user, temp_db, monkeypatch
    ):
        from backend.routes.ai import organize as organize_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(organize_module, '_run_structured_prompt',
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('offline')))
        _login(client, test_user)

        body = client.post('/admin/ai/organize-content', json={
            'title': 'Python 教程',
            'content': '这是一段关于 Python 教程 的技术学习总结，讲解原理和方法。',
            'categories': CATEGORIES,
        }).get_json()

        suggestion = body['suggestion']
        assert body['success'] is True
        assert suggestion['source'] == 'heuristic'
        assert suggestion['content_type'] == 'knowledge'
        assert suggestion['category'] == {'id': 1, 'name': '技术'}
        assert 'tokens_used' not in suggestion

    def test_ai_result_overrides_heuristics(
        self, client, test_user, temp_db, monkeypatch
    ):
        from backend.routes.ai import organize as organize_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(organize_module, '_run_structured_prompt',
                            lambda *a, **k: _ai_payload(
                                title='更好的标题', summary='AI 摘要',
                                tags=['  python ', '', 'flask'], content_type='idea',
                                category_name='生活'))
        _login(client, test_user)

        suggestion = client.post('/admin/ai/organize-content', json={
            'title': '原标题',
            'content': '随便写写的一段内容。',
            'categories': CATEGORIES,
            'post_id': 4,
        }).get_json()['suggestion']

        assert suggestion['source'] == 'ai'
        assert suggestion['title'] == '更好的标题'
        assert suggestion['summary'] == 'AI 摘要'
        assert suggestion['tags'] == ['python', 'flask']
        assert suggestion['content_type'] == 'idea'
        assert suggestion['category'] == {'id': 2, 'name': '生活'}
        assert suggestion['tokens_used'] == 120

        history = get_ai_tag_history(user_id=test_user['id'])
        assert history[0]['prompt'] == 'organize_content'

    def test_unknown_ai_category_keeps_heuristic_match(
        self, client, test_user, temp_db, monkeypatch
    ):
        from backend.routes.ai import organize as organize_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(organize_module, '_run_structured_prompt',
                            lambda *a, **k: _ai_payload(category_name='不存在的分类'))
        _login(client, test_user)

        suggestion = client.post('/admin/ai/organize-content', json={
            'title': '生活记录',
            'content': '今天的生活日常记录。',
            'categories': CATEGORIES,
        }).get_json()['suggestion']

        assert suggestion['category'] == {'id': 2, 'name': '生活'}

    def test_invalid_ai_json_falls_back(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import organize as organize_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(organize_module, '_run_structured_prompt',
                            lambda *a, **k: {'content': 'not json at all',
                                             'tokens_used': 1, 'model': 'm'})
        _login(client, test_user)

        suggestion = client.post('/admin/ai/organize-content', json={
            'content': '一段普通内容，用来测试解析失败时的降级。',
        }).get_json()['suggestion']

        assert suggestion['source'] == 'heuristic'

    def test_invalid_ai_content_type_and_tags_are_ignored(
        self, client, test_user, temp_db, monkeypatch
    ):
        from backend.routes.ai import organize as organize_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(organize_module, '_run_structured_prompt',
                            lambda *a, **k: _ai_payload(
                                tags='not-a-list', content_type='unknown'))
        _login(client, test_user)

        suggestion = client.post('/admin/ai/organize-content', json={
            'title': '知识总结',
            'content': '这是一篇关于 Python 知识总结的内容。',
            'post_id': 6,
        }).get_json()['suggestion']

        assert suggestion['source'] == 'ai'
        assert isinstance(suggestion['tags'], list)
        assert suggestion['content_type'] in {'daily', 'knowledge', 'idea'}

    def test_ai_tags_are_capped_at_five(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import organize as organize_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(organize_module, '_run_structured_prompt',
                            lambda *a, **k: _ai_payload(tags=[f't{i}' for i in range(8)]))
        _login(client, test_user)

        suggestion = client.post('/admin/ai/organize-content', json={
            'content': '内容内容内容。',
            'post_id': 8,
        }).get_json()['suggestion']

        assert suggestion['tags'] == ['t0', 't1', 't2', 't3', 't4']


class TestRestructureContent:

    def test_requires_login(self, client):
        assert client.post('/admin/ai/restructure',
                           json={'content': 'x'}).status_code == 401

    def test_empty_content_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/restructure', json={'content': ''})

        assert response.status_code == 400

    def test_disabled_feature_returns_400(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import organize as organize_module

        _enable_ai(test_user['id'], ai_tag_generation_enabled=False)
        monkeypatch.setattr(organize_module, '_run_structured_prompt',
                            lambda *a, **k: None)
        _login(client, test_user)

        response = client.post('/admin/ai/restructure', json={'content': 'body'})

        assert response.status_code == 400
        assert '未启用' in response.get_json()['error']

    def test_provider_error_returns_500(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import organize as organize_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(organize_module, '_run_structured_prompt',
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('down')))
        _login(client, test_user)

        assert client.post('/admin/ai/restructure',
                           json={'content': 'body'}).status_code == 500

    def test_code_fences_are_stripped(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import organize as organize_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(organize_module, '_run_structured_prompt',
                            lambda *a, **k: {
                                'content': '```html\n<h2>小节</h2>\n```',
                                'model': 'qwen-turbo', 'tokens_used': 50,
                                'input_tokens': 30, 'output_tokens': 20,
                            })
        _login(client, test_user)

        body = client.post('/admin/ai/restructure', json={
            'title': '标题', 'content': '正文', 'post_id': 11,
        }).get_json()

        assert body['success'] is True
        assert body['content'] == '<h2>小节</h2>'
        history = get_ai_tag_history(user_id=test_user['id'])
        assert history[0]['prompt'] == 'restructure'
        assert history[0]['post_id'] == 11

    def test_plain_html_is_returned_unchanged(
        self, client, test_user, temp_db, monkeypatch
    ):
        from backend.routes.ai import organize as organize_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(organize_module, '_run_structured_prompt',
                            lambda *a, **k: {
                                'content': '<p>正文</p>',
                                'model': 'qwen-turbo', 'tokens_used': 1,
                            })
        _login(client, test_user)

        body = client.post('/admin/ai/restructure', json={
            'content': '正文', 'post_id': 12,
        }).get_json()

        assert body['content'] == '<p>正文</p>'
