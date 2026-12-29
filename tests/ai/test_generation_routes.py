"""AI 生成类接口（标签/摘要/标题/续写/推荐）的路由层测试。

用假 TagGenerator 隔离真实模型调用，重点锁定参数校验、未配置/未启用分支、
错误码映射，以及成功路径是否真的写入历史记录。
"""

import pytest

from backend.models import (
    get_ai_tag_history,
    update_user_ai_config,
)

pytestmark = pytest.mark.integration

ENABLED_CONFIG = {
    'ai_tag_generation_enabled': True,
    'ai_provider': 'dashscope',
    'ai_model': 'qwen-turbo',
    'ai_api_key': 'sk-test',
}


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _enable_ai(user_id, **overrides):
    update_user_ai_config(user_id, {**ENABLED_CONFIG, **overrides})


class TestGenerateTags:

    def test_requires_login(self, client):
        response = client.post('/admin/ai/generate-tags', json={
            'title': 't', 'content': 'c',
        })

        assert response.status_code == 401

    def test_empty_title_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/generate-tags', json={
            'title': '   ', 'content': 'body',
        })

        assert response.status_code == 400
        assert response.get_json()['error'] == '文章标题不能为空'

    def test_empty_content_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/generate-tags', json={
            'title': 'title', 'content': '',
        })

        assert response.status_code == 400
        assert response.get_json()['error'] == '文章内容不能为空'

    def test_missing_api_key_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/generate-tags', json={
            'title': 'title', 'content': 'body',
        })

        assert response.status_code == 400
        assert 'API密钥未配置' in response.get_json()['error']

    def test_disabled_feature_returns_400(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'], ai_tag_generation_enabled=False)
        monkeypatch.setattr(generation_module.TagGenerator, 'generate_for_post',
                            classmethod(lambda cls, **kwargs: None))
        _login(client, test_user)

        response = client.post('/admin/ai/generate-tags', json={
            'title': 'title', 'content': 'body',
        })

        assert response.status_code == 400
        assert '未启用' in response.get_json()['error']

    def test_success_returns_tags_and_records_history(
        self, client, test_user, temp_db, monkeypatch
    ):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(generation_module.TagGenerator, 'generate_for_post',
                            classmethod(lambda cls, **kwargs: {
                                'tags': ['python', 'flask'],
                                'tokens_used': 1500,
                                'input_tokens': 1000,
                                'output_tokens': 500,
                                'model': 'qwen-turbo',
                                'cost': 0.0006,
                                'currency': 'CNY',
                            }))
        _login(client, test_user)

        response = client.post('/admin/ai/generate-tags', json={
            'title': 'title', 'content': 'body', 'post_id': '7',
        })

        assert response.status_code == 200
        body = response.get_json()
        assert body['success'] is True
        assert body['tags'] == ['python', 'flask']
        assert body['model'] == 'qwen-turbo'
        assert body['tokens_used'] == 1500

        history = get_ai_tag_history(user_id=test_user['id'])
        assert history[0]['post_id'] == 7
        assert 'python' in str(history[0]['generated_tags'])

    def test_history_failure_does_not_break_response(
        self, client, test_user, temp_db, monkeypatch
    ):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(generation_module.TagGenerator, 'generate_for_post',
                            classmethod(lambda cls, **kwargs: {
                                'tags': ['a'], 'tokens_used': 1, 'model': 'qwen-turbo',
                            }))

        def _boom(**kwargs):
            raise RuntimeError('history table locked')

        monkeypatch.setattr(generation_module, 'save_ai_tag_history', _boom)
        _login(client, test_user)

        response = client.post('/admin/ai/generate-tags', json={
            'title': 'title', 'content': 'body',
        })

        assert response.status_code == 200
        assert response.get_json()['tags'] == ['a']

    def test_api_pattern_error_returns_friendly_400(
        self, client, test_user, temp_db, monkeypatch
    ):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])

        def _raise(**kwargs):
            raise RuntimeError("key did not match the expected pattern")

        monkeypatch.setattr(generation_module.TagGenerator, 'generate_for_post', _raise)
        _login(client, test_user)

        response = client.post('/admin/ai/generate-tags', json={
            'title': 'title', 'content': 'body',
        })

        assert response.status_code == 400
        assert 'API配置验证失败' in response.get_json()['error']

    def test_value_error_is_reported_as_400(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])

        def _raise(**kwargs):
            raise ValueError('API密钥未配置')

        monkeypatch.setattr(generation_module.TagGenerator, 'generate_for_post', _raise)
        _login(client, test_user)

        response = client.post('/admin/ai/generate-tags', json={
            'title': 'title', 'content': 'body',
        })

        assert response.status_code == 400
        assert response.get_json()['error'] == 'API密钥未配置'

    def test_unexpected_error_returns_500(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])

        def _raise(**kwargs):
            raise RuntimeError('upstream down')

        monkeypatch.setattr(generation_module.TagGenerator, 'generate_for_post', _raise)
        _login(client, test_user)

        response = client.post('/admin/ai/generate-tags', json={
            'title': 'title', 'content': 'body',
        })

        assert response.status_code == 500
        assert '标签生成失败' in response.get_json()['error']


class TestGenerateSummary:

    def test_empty_title_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/generate-summary', json={
            'title': '', 'content': 'body',
        })

        assert response.status_code == 400

    def test_empty_content_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/generate-summary', json={
            'title': 'title', 'content': ' ',
        })

        assert response.status_code == 400

    def test_disabled_feature_returns_400(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'], ai_tag_generation_enabled=False)
        monkeypatch.setattr(generation_module.TagGenerator, 'generate_summary',
                            classmethod(lambda cls, **kwargs: None))
        _login(client, test_user)

        response = client.post('/admin/ai/generate-summary', json={
            'title': 'title', 'content': 'body',
        })

        assert response.status_code == 400
        assert '未启用' in response.get_json()['error']

    def test_success_returns_summary(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])
        captured = {}

        def _fake(cls, **kwargs):
            captured.update(kwargs)
            return {'summary': '一句话摘要', 'tokens_used': 30, 'model': 'qwen-turbo'}

        monkeypatch.setattr(generation_module.TagGenerator, 'generate_summary',
                            classmethod(_fake))
        _login(client, test_user)

        response = client.post('/admin/ai/generate-summary', json={
            'title': 'title', 'content': 'body', 'max_length': 50, 'post_id': 3,
        })

        assert response.status_code == 200
        assert response.get_json()['summary'] == '一句话摘要'
        assert captured['max_length'] == 50
        history = get_ai_tag_history(user_id=test_user['id'])
        assert history[0]['post_id'] == 3

    def test_provider_error_returns_500(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])

        def _raise(**kwargs):
            raise RuntimeError('quota exceeded')

        monkeypatch.setattr(generation_module.TagGenerator, 'generate_summary', _raise)
        _login(client, test_user)

        response = client.post('/admin/ai/generate-summary', json={
            'title': 'title', 'content': 'body',
        })

        assert response.status_code == 500


class TestGenerateTitle:

    def test_empty_content_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/generate-title', json={'content': ''})

        assert response.status_code == 400

    def test_without_api_key_returns_heuristic_and_reason(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/generate-title', json={
            'content': '这是一段没有配置 AI 时也应该能生成标题的正文内容。',
        })

        body = response.get_json()
        assert body['success'] is True
        assert body['source'] == 'heuristic'
        assert body['title']
        assert body['ai_error']

    def test_disabled_config_reports_reason(self, client, test_user, temp_db):
        _enable_ai(test_user['id'], ai_tag_generation_enabled=False)
        _login(client, test_user)

        body = client.post('/admin/ai/generate-title', json={
            'content': '正文内容足够长以生成启发式标题。',
        }).get_json()

        assert body['source'] == 'heuristic'
        assert '未启用' in body['ai_error']

    def test_ai_exception_falls_back_to_heuristic(
        self, client, test_user, temp_db, monkeypatch
    ):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(generation_module, '_run_structured_prompt',
                            lambda *args, **kwargs: (_ for _ in ()).throw(
                                RuntimeError('model offline')))
        _login(client, test_user)

        body = client.post('/admin/ai/generate-title', json={
            'content': '正文内容足够长以生成一个启发式标题。',
        }).get_json()

        assert body['source'] == 'heuristic'
        assert 'model offline' in body['ai_error']

    def test_ai_success_records_history(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])
        monkeypatch.setattr(generation_module, '_run_structured_prompt',
                            lambda *args, **kwargs: {
                                'content': '"AI 标题"', 'model': 'qwen-turbo',
                                'tokens_used': 12, 'input_tokens': 6, 'output_tokens': 6,
                            })
        _login(client, test_user)

        body = client.post('/admin/ai/generate-title', json={
            'content': '正文内容足够长。', 'post_id': 9,
        }).get_json()

        assert body['source'] == 'ai'
        assert body['title'] == 'AI 标题'
        history = get_ai_tag_history(user_id=test_user['id'])
        assert history[0]['post_id'] == 9


class TestContinueWriting:

    def test_empty_title_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/continue-writing', json={
            'title': '', 'content': 'body',
        })

        assert response.status_code == 400

    def test_empty_content_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/continue-writing', json={
            'title': 'title', 'content': '',
        })

        assert response.status_code == 400

    def test_disabled_feature_returns_400(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'], ai_tag_generation_enabled=False)
        monkeypatch.setattr(generation_module.TagGenerator, 'continue_writing',
                            classmethod(lambda cls, **kwargs: None))
        _login(client, test_user)

        response = client.post('/admin/ai/continue-writing', json={
            'title': 'title', 'content': 'body',
        })

        assert response.status_code == 400

    def test_success_returns_continuation(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])
        captured = {}

        def _fake(cls, **kwargs):
            captured.update(kwargs)
            return {'continuation': '续写内容', 'tokens_used': 40, 'model': 'qwen-turbo'}

        monkeypatch.setattr(generation_module.TagGenerator, 'continue_writing',
                            classmethod(_fake))
        _login(client, test_user)

        body = client.post('/admin/ai/continue-writing', json={
            'title': 'title', 'content': 'body', 'continuation_length': 120,
            'post_id': 5,
        }).get_json()

        assert body['continuation'] == '续写内容'
        assert captured['continuation_length'] == 120

    def test_provider_error_returns_500(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])

        def _raise(**kwargs):
            raise RuntimeError('timeout')

        monkeypatch.setattr(generation_module.TagGenerator, 'continue_writing', _raise)
        _login(client, test_user)

        assert client.post('/admin/ai/continue-writing', json={
            'title': 'title', 'content': 'body',
        }).status_code == 500


class TestRecommendPosts:

    def test_missing_post_id_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/recommend-posts', json={
            'title': 'title', 'content': 'body',
        })

        assert response.status_code == 400
        assert response.get_json()['error'] == '文章ID不能为空'

    def test_missing_title_or_content_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/ai/recommend-posts', json={
            'post_id': 1, 'title': 'title', 'content': '',
        })

        assert response.status_code == 400

    def test_disabled_feature_returns_400(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'], ai_tag_generation_enabled=False)
        monkeypatch.setattr(generation_module.TagGenerator, 'recommend_related_posts',
                            classmethod(lambda cls, **kwargs: None))
        _login(client, test_user)

        response = client.post('/admin/ai/recommend-posts', json={
            'post_id': 1, 'title': 'title', 'content': 'body',
        })

        assert response.status_code == 400

    def test_success_returns_recommendations(
        self, client, test_user, temp_db, monkeypatch
    ):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])
        captured = {}
        recommendations = [{'id': 2, 'title': 'Next', 'url': '/post/2'}]

        def _fake(cls, **kwargs):
            captured.update(kwargs)
            return {
                'recommendations': recommendations,
                'tokens_used': 60,
                'model': 'qwen-turbo',
            }

        monkeypatch.setattr(generation_module.TagGenerator, 'recommend_related_posts',
                            classmethod(_fake))
        _login(client, test_user)

        body = client.post('/admin/ai/recommend-posts', json={
            'post_id': 1, 'title': 'title', 'content': 'body', 'max_recommendations': 5,
        }).get_json()

        assert body['success'] is True
        assert body['recommendations'] == recommendations
        assert captured['current_post_id'] == 1
        assert captured['max_recommendations'] == 5

    def test_provider_error_returns_500(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.ai import generation as generation_module

        _enable_ai(test_user['id'])

        def _raise(**kwargs):
            raise RuntimeError('bad gateway')

        monkeypatch.setattr(generation_module.TagGenerator, 'recommend_related_posts', _raise)
        _login(client, test_user)

        assert client.post('/admin/ai/recommend-posts', json={
            'post_id': 1, 'title': 'title', 'content': 'body',
        }).status_code == 500
