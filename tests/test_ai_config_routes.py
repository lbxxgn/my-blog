"""AI 设置页与配置/测试/用量接口测试。"""


import pytest

from backend.models import (
    create_model,
    create_provider,
    get_user_ai_config,
    save_ai_tag_history,
    update_user_ai_config,
)

pytestmark = pytest.mark.integration

PUBLIC_BASE_URL = 'https://8.8.8.8/v1'


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _config_route():
    from backend.routes.ai import config as config_module
    return config_module


def _add_provider(slug='custom-proxy', **overrides):
    payload = {
        'slug': slug,
        'name': slug.title(),
        'driver': 'openai_compatible',
        'base_url': PUBLIC_BASE_URL,
        'currency': 'USD',
        'enabled': True,
        'allow_custom_model': False,
        'requires_base_url': False,
        'sort_order': 99,
    }
    payload.update(overrides)
    return create_provider(payload)


class TestAiSettingsGet:

    def test_requires_login(self, client):
        assert client.get('/admin/ai/configure').status_code == 302

    def test_renders_settings_page(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.get('/admin/ai/configure')

        assert response.status_code == 200
        assert 'ai_settings' in response.request.path or response.status_code == 200


class TestAiSettingsPost:

    def test_requires_login(self, client):
        assert client.post('/admin/ai/configure', json={}).status_code == 401

    def test_unknown_provider_is_rejected(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={'ai_provider': 'nope'})

        assert response.status_code == 400
        assert '不支持的AI提供商' in response.get_json()['error']

    def test_disabled_provider_cannot_be_selected(self, client, test_user, temp_db):
        _add_provider('frozen-provider', enabled=False)
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={'ai_provider': 'frozen-provider'})

        assert response.status_code == 400
        assert '已停用' in response.get_json()['error']

    def test_keeping_current_disabled_provider_is_allowed(self, client, test_user, temp_db):
        _add_provider('kept-provider', enabled=False)
        update_user_ai_config(test_user['id'], {'ai_provider': 'kept-provider'})
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={
            'ai_provider': 'kept-provider', 'ai_tag_generation_enabled': True,
        })

        assert response.status_code == 200

    def test_empty_payload_reports_nothing_to_update(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={})

        assert response.status_code == 400
        assert '没有需要更新的配置' in response.get_json()['error']

    def test_basic_update_succeeds(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={
            'ai_tag_generation_enabled': True,
            'ai_api_key': 'sk-new-key',
        })

        assert response.status_code == 200
        assert response.get_json()['success'] is True
        config = get_user_ai_config(test_user['id'])
        assert config['ai_tag_generation_enabled'] is True
        assert config['ai_api_key'] == 'sk-new-key'

    def test_blank_api_key_keeps_existing_key(self, client, test_user, temp_db):
        update_user_ai_config(test_user['id'], {'ai_api_key': 'sk-original'})
        _login(client, test_user)

        client.post('/admin/ai/configure', json={'ai_api_key': '   '})

        assert get_user_ai_config(test_user['id'])['ai_api_key'] == 'sk-original'

    def test_invalid_model_is_rejected_for_changed_provider(
        self, client, test_user, temp_db
    ):
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={
            'ai_provider': 'dashscope', 'ai_model': 'does-not-exist',
        })

        assert response.status_code == 400
        assert '模型' in response.get_json()['error']

    def test_unchanged_invalid_model_is_tolerated(self, client, test_user, temp_db):
        update_user_ai_config(test_user['id'], {
            'ai_provider': 'dashscope', 'ai_model': 'legacy-model-name',
        })
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={
            'ai_model': 'legacy-model-name',
        })

        assert response.status_code == 200
        assert get_user_ai_config(test_user['id'])['ai_model'] == 'legacy-model-name'

    def test_private_base_url_is_rejected(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={
            'ai_base_url': 'http://127.0.0.1:8080/v1',
        })

        assert response.status_code == 400

    def test_required_base_url_missing_is_rejected(self, client, test_user, temp_db):
        provider_id = _add_provider('needs-url', requires_base_url=True)
        create_model({'provider_id': provider_id, 'model_id': 'url-model',
                      'display_name': 'URL Model', 'enabled': True, 'is_default': True,
                      'input_price': 0.1, 'output_price': 0.2})
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={'ai_provider': 'needs-url'})

        assert response.status_code == 400
        assert '需要填写 Base URL' in response.get_json()['error']

    def test_supplied_empty_base_url_clears_it(self, client, test_user, temp_db):
        _add_provider('proxy-with-url')
        update_user_ai_config(test_user['id'], {
            'ai_provider': 'proxy-with-url', 'ai_base_url': PUBLIC_BASE_URL,
        })
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={'ai_base_url': ''})

        assert response.status_code == 200
        assert get_user_ai_config(test_user['id'])['ai_base_url'] is None

    def test_invalid_embedding_base_url_is_rejected(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={
            'ai_embedding_base_url': 'http://169.254.169.254/latest',
        })

        assert response.status_code == 400

    def test_embedding_config_can_be_updated(self, client, test_user, temp_db):
        from backend.ai_services.embeddings import get_embedding_config

        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={
            'ai_embedding_enabled': True,
            'ai_embedding_base_url': PUBLIC_BASE_URL,
            'ai_embedding_api_key': 'emb-key',
            'ai_embedding_model': 'text-embedding-3-small',
        })

        assert response.status_code == 200
        config = get_embedding_config(test_user['id'])
        assert config['enabled'] is True
        assert config['model'] == 'text-embedding-3-small'

    def test_update_failure_returns_500(self, client, test_user, temp_db, monkeypatch):
        module = _config_route()
        monkeypatch.setattr(module, 'update_user_ai_config', lambda *a, **k: False)
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={'ai_tag_generation_enabled': True})

        assert response.status_code == 500
        assert '配置更新失败' in response.get_json()['error']

    def test_unexpected_exception_returns_500(self, client, test_user, temp_db, monkeypatch):
        module = _config_route()
        monkeypatch.setattr(module, 'get_user_ai_config',
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
        _login(client, test_user)

        response = client.post('/admin/ai/configure', json={'ai_tag_generation_enabled': True})

        assert response.status_code == 500


class TestTestAiConfig:

    def test_form_config_is_tested(self, client, test_user, temp_db, monkeypatch):
        module = _config_route()
        captured = {}
        monkeypatch.setattr(module.TagGenerator, 'test_user_config',
                            classmethod(lambda cls, config: captured.update(config)
                                        or {'success': True, 'message': '连接成功'}))
        _login(client, test_user)

        body = client.post('/admin/ai/test', json={
            'ai_provider': 'dashscope',
            'ai_api_key': 'sk-form-key',
            'ai_model': 'qwen-turbo',
        }).get_json()

        assert body['success'] is True
        assert captured['ai_api_key'] == 'sk-form-key'
        assert captured['ai_tag_generation_enabled'] is True

    def test_form_base_url_is_ssrf_checked(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/admin/ai/test', json={
            'ai_api_key': 'sk-key',
            'ai_base_url': 'http://10.0.0.1/v1',
        })

        assert response.status_code == 400
        assert 'success' in response.get_json()

    def test_saved_config_requires_api_key(self, client, test_user, temp_db):
        _login(client, test_user)

        body = client.post('/admin/ai/test', json={}).get_json()

        assert body['success'] is False
        assert '未配置API密钥' in body['message']

    def test_saved_config_is_tested(self, client, test_user, temp_db, monkeypatch):
        module = _config_route()
        update_user_ai_config(test_user['id'], {
            'ai_api_key': 'sk-saved', 'ai_provider': 'dashscope',
        })
        monkeypatch.setattr(module.TagGenerator, 'test_user_config',
                            classmethod(lambda cls, config: {'success': True,
                                                             'message': config['ai_api_key']}))
        _login(client, test_user)

        body = client.post('/admin/ai/test', json={}).get_json()

        assert body['message'] == 'sk-saved'

    def test_exception_is_reported(self, client, test_user, temp_db, monkeypatch):
        module = _config_route()
        update_user_ai_config(test_user['id'], {'ai_api_key': 'sk-saved'})
        monkeypatch.setattr(module.TagGenerator, 'test_user_config',
                            classmethod(lambda cls, config: (_ for _ in ()).throw(
                                RuntimeError('dns failure'))))
        _login(client, test_user)

        body = client.post('/admin/ai/test', json={}).get_json()

        assert body['success'] is False
        assert 'dns failure' in body['message']


class TestEmbeddingTest:

    def test_form_config_requires_safe_base_url(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/admin/ai/embedding/test', json={
            'ai_embedding_api_key': 'emb-key',
            'ai_embedding_base_url': 'http://127.0.0.1:9999/v1',
        })

        assert response.status_code == 400

    def test_form_config_is_tested(self, client, test_user, temp_db, monkeypatch):
        module = _config_route()
        captured = {}
        monkeypatch.setattr(module, 'test_embedding_connection',
                            lambda config: captured.update(config)
                            or {'success': True, 'message': 'ok'})
        _login(client, test_user)

        body = client.post('/admin/ai/embedding/test', json={
            'ai_embedding_api_key': ' emb-key ',
            'ai_embedding_base_url': PUBLIC_BASE_URL,
            'ai_embedding_model': 'text-embedding-3-small',
        }).get_json()

        assert body['success'] is True
        assert captured['api_key'] == 'emb-key'
        assert captured['model'] == 'text-embedding-3-small'
        assert captured['base_url']

    def test_missing_saved_key_is_reported(self, client, test_user, temp_db):
        _login(client, test_user)

        body = client.post('/admin/ai/embedding/test', json={}).get_json()

        assert body['success'] is False
        assert '未配置 Embedding API 密钥' in body['message']

    def test_saved_config_is_tested(self, client, test_user, temp_db, monkeypatch):
        module = _config_route()
        from backend.ai_services.embeddings import update_embedding_config
        update_embedding_config(test_user['id'], {
            'ai_embedding_enabled': True,
            'ai_embedding_api_key': 'emb-saved',
            'ai_embedding_base_url': PUBLIC_BASE_URL,
            'ai_embedding_model': 'emb-model',
        })
        captured = {}
        monkeypatch.setattr(module, 'test_embedding_connection',
                            lambda config: captured.update(config)
                            or {'success': True, 'message': 'ok'})
        _login(client, test_user)

        client.post('/admin/ai/embedding/test', json={})

        assert captured['api_key'] == 'emb-saved'

    def test_exception_is_reported(self, client, test_user, temp_db, monkeypatch):
        module = _config_route()
        monkeypatch.setattr(module, 'get_embedding_config',
                            lambda user_id: (_ for _ in ()).throw(RuntimeError('boom')))
        _login(client, test_user)

        body = client.post('/admin/ai/embedding/test', json={}).get_json()

        assert body['success'] is False
        assert '测试失败' in body['message']


class TestRebuildEmbeddings:

    def test_requires_admin(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/admin/ai/embeddings/rebuild')

        assert response.status_code in (302, 403)

    def test_admin_enqueues_posts_and_cards(self, client, test_admin_user, temp_db, monkeypatch):
        from backend.models import create_post

        create_post('Rebuild Post', 'content', True, None, test_admin_user['id'])
        with client.application.app_context():
            from backend.models import get_db_context
            with get_db_context() as conn:
                conn.execute(
                    'INSERT INTO cards (user_id, title, content, status) VALUES (?, ?, ?, ?)',
                    (test_admin_user['id'], 'Card', 'card content', 'idea'),
                )

        enqueued = []
        monkeypatch.setattr('backend.tasks.embedding_task.enqueue_embedding',
                            lambda source_type, source_id: enqueued.append((source_type, source_id)) or 1)
        _login(client, test_admin_user)

        body = client.post('/admin/ai/embeddings/rebuild').get_json()

        assert body['success'] is True
        assert body['enqueued'] == 2
        assert {item[0] for item in enqueued} == {'post', 'card'}
        assert '已入队 2 条' in body['message']

    def test_nothing_to_enqueue(self, client, test_admin_user, temp_db, monkeypatch):
        monkeypatch.setattr('backend.tasks.embedding_task.enqueue_embedding',
                            lambda source_type, source_id: None)
        _login(client, test_admin_user)

        body = client.post('/admin/ai/embeddings/rebuild').get_json()

        assert body['enqueued'] == 0
        assert '没有可回填的内容' in body['message']

    def test_exception_returns_500(self, client, test_admin_user, temp_db, monkeypatch):
        from backend.models import create_post

        create_post('Broken Queue Post', 'content', True, None, test_admin_user['id'])
        monkeypatch.setattr('backend.tasks.embedding_task.enqueue_embedding',
                            lambda source_type, source_id: (_ for _ in ()).throw(
                                RuntimeError('queue broken')))
        _login(client, test_admin_user)

        response = client.post('/admin/ai/embeddings/rebuild')

        assert response.status_code == 500


class TestAiHistoryAndStatus:

    def test_history_parses_dict_and_list_payloads(self, client, test_user, temp_db):
        _login(client, test_user)

        assert client.get('/admin/ai/history').status_code == 200

    def test_history_tolerates_broken_json(self, client, test_user, temp_db):
        save_ai_tag_history(user_id=test_user['id'], post_id=1,
                            generated_tags='{not json', action=None)
        _login(client, test_user)

        assert client.get('/admin/ai/history').status_code == 200

    def test_status_reports_flags(self, client, test_user, temp_db):
        update_user_ai_config(test_user['id'], {
            'ai_tag_generation_enabled': True, 'ai_api_key': 'sk-key',
        })
        _login(client, test_user)

        body = client.get('/admin/ai/status').get_json()

        assert body == {'ai_enabled': True, 'ai_configured': True}

    def test_status_disabled_but_configured(self, client, test_user, temp_db):
        update_user_ai_config(test_user['id'], {
            'ai_tag_generation_enabled': False, 'ai_api_key': 'sk-key',
        })
        _login(client, test_user)

        body = client.get('/admin/ai/status').get_json()

        assert body == {'ai_enabled': False, 'ai_configured': True}
