"""用户多供应商 AI 配置测试：保存多个供应商、切换当前模型、编辑、删除、测试与迁移。"""

import sqlite3

import pytest

from backend.models import (
    CatalogError,
    create_model,
    create_provider,
    create_user,
    delete_model,
    delete_provider,
    get_user_ai_config,
    get_user_ai_provider,
    get_user_by_id,
    list_user_ai_providers,
    save_user_ai_provider,
)

pytestmark = pytest.mark.integration

PUBLIC_BASE_URL = 'https://8.8.8.8/v1'


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _create_custom_provider(slug='moonshot', **overrides):
    payload = {
        'slug': slug,
        'name': slug.title(),
        'driver': 'openai_compatible',
        'base_url': PUBLIC_BASE_URL,
        'currency': 'CNY',
        'enabled': True,
        'allow_custom_model': False,
        'requires_base_url': False,
        'sort_order': 90,
    }
    payload.update(overrides)
    return create_provider(payload)


def _create_custom_model(provider_id, model_id='moonshot-v1-8k', **overrides):
    payload = {
        'provider_id': provider_id,
        'model_id': model_id,
        'display_name': model_id,
        'enabled': True,
        'is_default': False,
    }
    payload.update(overrides)
    return create_model(payload)


def _add_config(client, provider, model, api_key, activate=False, base_url=''):
    return client.post('/admin/ai/providers', json={
        'provider': provider,
        'model': model,
        'api_key': api_key,
        'base_url': base_url,
        'activate': activate,
    })


def _assert_keys_encrypted(user_id):
    from backend.models import get_db_context
    with get_db_context() as conn:
        rows = conn.execute(
            'SELECT api_key FROM user_ai_providers WHERE user_id = ?', (user_id,)
        ).fetchall()
        user_row = conn.execute(
            'SELECT ai_api_key FROM users WHERE id = ?', (user_id,)
        ).fetchone()
    for row in rows:
        assert row['api_key'].startswith('enc:v1:')
    if user_row['ai_api_key']:
        assert user_row['ai_api_key'].startswith('enc:v1:')
    return [row['api_key'] for row in rows]


class TestMultipleProviderSettings:

    def test_save_multiple_then_activate_switch(self, client, test_user, temp_db):
        provider_id = _create_custom_provider()
        _create_custom_model(provider_id, is_default=True)
        _login(client, test_user)

        first = _add_config(client, 'deepseek', 'deepseek-flash', 'sk-deep-secret')
        assert first.status_code == 200
        assert first.get_json()['active'] is True
        first_id = first.get_json()['id']

        config = get_user_ai_config(test_user['id'])
        assert config['ai_provider'] == 'deepseek'
        assert config['ai_model'] == 'deepseek-flash'
        assert config['ai_api_key'] == 'sk-deep-secret'

        second = _add_config(client, 'moonshot', 'moonshot-v1-8k', 'sk-moon-secret')
        assert second.status_code == 200
        assert second.get_json()['active'] is False
        second_id = second.get_json()['id']

        # 新增第二条配置默认不切换当前模型
        assert get_user_ai_config(test_user['id'])['ai_provider'] == 'deepseek'
        saved = list_user_ai_providers(test_user['id'])
        assert len(saved) == 2
        assert {item['provider'] for item in saved} == {'deepseek', 'moonshot'}
        assert [item['provider'] for item in saved if item['is_active']] == ['deepseek']

        response = client.post(f'/admin/ai/providers/{second_id}/activate')
        assert response.status_code == 200
        config = get_user_ai_config(test_user['id'])
        assert config['ai_provider'] == 'moonshot'
        assert config['ai_model'] == 'moonshot-v1-8k'
        assert config['ai_api_key'] == 'sk-moon-secret'
        assert config['ai_config_id'] == second_id

        stored_keys = _assert_keys_encrypted(test_user['id'])
        assert all('sk-deep-secret' not in key and 'sk-moon-secret' not in key for key in stored_keys)

        page = client.get('/admin/ai/configure').get_data(as_text=True)
        assert 'Moonshot' in page
        assert 'DeepSeek' in page
        assert '当前使用' in page
        assert 'sk-deep-secret' not in page
        assert 'sk-moon-secret' not in page
        assert '****cret' in page
        assert f'data-id="{first_id}"' in page
        assert f'data-id="{second_id}"' in page

    def test_edit_saved_config_keeps_key_when_blank_and_keeps_active(self, client, test_user, temp_db):
        provider_id = _create_custom_provider()
        _create_custom_model(provider_id, 'model-a', is_default=True)
        _create_custom_model(provider_id, 'model-b')
        _login(client, test_user)

        config_id = _add_config(
            client, 'moonshot', 'model-a', 'sk-keep-secret', activate=True
        ).get_json()['id']

        response = client.post('/admin/ai/providers', json={
            'id': config_id,
            'provider': 'moonshot',
            'model': 'model-b',
            'api_key': '',
            'base_url': '',
            'activate': False,
        })
        assert response.status_code == 200
        config = get_user_ai_config(test_user['id'])
        assert config['ai_provider'] == 'moonshot'
        assert config['ai_model'] == 'model-b'
        assert config['ai_api_key'] == 'sk-keep-secret'
        assert len(list_user_ai_providers(test_user['id'])) == 1

        # 修改密钥并保留为当前配置
        response = client.post('/admin/ai/providers', json={
            'id': config_id,
            'provider': 'moonshot',
            'model': 'model-b',
            'api_key': 'sk-new-secret',
            'base_url': '',
            'activate': True,
        })
        assert response.status_code == 200
        assert get_user_ai_config(test_user['id'])['ai_api_key'] == 'sk-new-secret'

    def test_duplicate_provider_and_provider_change_rejected(self, client, test_user, temp_db):
        provider_id = _create_custom_provider()
        _create_custom_model(provider_id, is_default=True)
        _login(client, test_user)

        config_id = _add_config(
            client, 'moonshot', 'moonshot-v1-8k', 'sk-first'
        ).get_json()['id']

        duplicate = _add_config(client, 'moonshot', 'moonshot-v1-8k', 'sk-second')
        assert duplicate.status_code == 409
        assert '已有配置' in duplicate.get_json()['error']

        change_provider = client.post('/admin/ai/providers', json={
            'id': config_id,
            'provider': 'deepseek',
            'model': 'deepseek-flash',
            'api_key': '',
            'base_url': '',
        })
        assert change_provider.status_code == 400
        assert '供应商不可修改' in change_provider.get_json()['error']

    def test_validation_for_new_and_legacy_urls(self, client, test_user, temp_db):
        _login(client, test_user)

        missing_key = _add_config(client, 'deepseek', 'deepseek-flash', '')
        assert missing_key.status_code == 400
        assert 'API 密钥' in missing_key.get_json()['error']

        invalid_model = _add_config(client, 'deepseek', 'not-a-model', 'sk-test')
        assert invalid_model.status_code == 400
        assert '模型' in invalid_model.get_json()['error']

        missing_url = _add_config(client, 'custom', 'some-model', 'sk-test', base_url='')
        assert missing_url.status_code == 400
        assert 'Base URL' in missing_url.get_json()['error']

        private_url = _add_config(
            client, 'custom', 'some-model', 'sk-test',
            base_url='http://127.0.0.1:8080/v1')
        assert private_url.status_code == 400

        _create_custom_provider('frozen', enabled=False)
        disabled = _add_config(client, 'frozen', 'model-x', 'sk-test')
        assert disabled.status_code == 400
        assert '已停用' in disabled.get_json()['error']

    def test_disabled_provider_saved_config_can_be_edited_but_not_activated(
            self, client, test_user, temp_db):
        provider_id = _create_custom_provider('frozen', enabled=False)
        _create_custom_model(provider_id, 'frozen-model')
        user_id = test_user['id']
        from backend.models import save_user_ai_provider as save_cfg
        config_id = save_cfg(
            user_id, 'frozen', 'frozen-model', api_key='sk-frozen', activate=False
        )['id']
        save_user_ai_provider(user_id, 'deepseek', 'deepseek-flash',
                              api_key='sk-deep', activate=True)
        _login(client, test_user)

        activate = client.post(f'/admin/ai/providers/{config_id}/activate')
        assert activate.status_code == 400
        assert '已停用' in activate.get_json()['error']

        edit = client.post('/admin/ai/providers', json={
            'id': config_id,
            'provider': 'frozen',
            'model': 'frozen-model',
            'api_key': '',
            'base_url': '',
            'activate': False,
        })
        assert edit.status_code == 200
        assert get_user_ai_config(user_id)['ai_provider'] == 'deepseek'

    def test_delete_active_promotes_remaining_and_last_clears(self, client, test_user, temp_db):
        provider_id = _create_custom_provider()
        _create_custom_model(provider_id, is_default=True)
        _login(client, test_user)

        first_id = _add_config(
            client, 'deepseek', 'deepseek-flash', 'sk-deep'
        ).get_json()['id']
        second_id = _add_config(
            client, 'moonshot', 'moonshot-v1-8k', 'sk-moon'
        ).get_json()['id']
        assert client.post(f'/admin/ai/providers/{second_id}/activate').status_code == 200

        response = client.post(f'/admin/ai/providers/{second_id}/delete')
        assert response.status_code == 200
        assert response.get_json()['active_id'] == first_id
        config = get_user_ai_config(test_user['id'])
        assert config['ai_provider'] == 'deepseek'
        assert config['ai_api_key'] == 'sk-deep'

        response = client.post(f'/admin/ai/providers/{first_id}/delete')
        assert response.status_code == 200
        assert response.get_json()['active_id'] is None
        assert list_user_ai_providers(test_user['id']) == []
        config = get_user_ai_config(test_user['id'])
        assert config['ai_api_key'] is None

    def test_cross_user_cannot_manage_other_config(self, client, test_user, temp_db):
        provider_id = _create_custom_provider()
        _create_custom_model(provider_id, is_default=True)
        owner_id = test_user['id']
        config_id = save_user_ai_provider(
            owner_id, 'moonshot', 'moonshot-v1-8k', api_key='sk-owner', activate=True
        )['id']

        from werkzeug.security import generate_password_hash
        other_id = create_user('other_owner', generate_password_hash('OtherPass123!'))
        other_row = get_user_by_id(other_id)
        _login(client, {
            'username': other_row['username'],
            'password': 'OtherPass123!',
        })

        assert client.post(f'/admin/ai/providers/{config_id}/activate').status_code == 404
        assert client.post(f'/admin/ai/providers/{config_id}/delete').status_code == 404
        assert client.post(f'/admin/ai/providers/{config_id}/test').status_code == 404
        assert client.post('/admin/ai/providers', json={
            'id': config_id,
            'provider': 'moonshot',
            'model': 'moonshot-v1-8k',
            'api_key': 'sk-stolen',
        }).status_code == 404
        assert get_user_ai_provider(owner_id, config_id)['is_active'] is True

        page = client.get('/admin/ai/configure').get_data(as_text=True)
        assert '****wner' not in page
        assert 'sk-owner' not in page

    def test_test_saved_config_and_form_test_with_config_id(
            self, client, test_user, temp_db, monkeypatch):
        provider_id = _create_custom_provider()
        _create_custom_model(provider_id, is_default=True)
        _login(client, test_user)
        config_id = _add_config(
            client, 'moonshot', 'moonshot-v1-8k', 'sk-saved-secret'
        ).get_json()['id']

        from backend.routes.ai import config as config_module
        from backend.routes.ai import providers as providers_module
        captured = []

        def fake_test(cls, config):
            captured.append(dict(config))
            return {'success': True, 'message': '连接成功'}

        monkeypatch.setattr(config_module.TagGenerator, 'test_user_config', classmethod(fake_test))
        monkeypatch.setattr(providers_module.TagGenerator, 'test_user_config', classmethod(fake_test))

        saved_test = client.post(f'/admin/ai/providers/{config_id}/test').get_json()
        assert saved_test['success'] is True
        assert captured[-1]['ai_api_key'] == 'sk-saved-secret'
        assert captured[-1]['ai_provider'] == 'moonshot'

        form_test = client.post('/admin/ai/test', json={
            'ai_config_id': config_id,
            'ai_provider': 'moonshot',
            'ai_model': 'moonshot-v1-8k',
            'ai_api_key': '',
            'ai_base_url': '',
        }).get_json()
        assert form_test['success'] is True
        assert captured[-1]['ai_api_key'] == 'sk-saved-secret'
        assert captured[-1]['ai_tag_generation_enabled'] is True

    def test_legacy_configure_route_reuses_saved_provider_row(
            self, client, test_user, temp_db):
        provider_id = _create_custom_provider()
        _create_custom_model(provider_id, is_default=True)
        _login(client, test_user)
        _add_config(client, 'moonshot', 'moonshot-v1-8k', 'sk-moon')

        response = client.post('/admin/ai/configure', json={
            'ai_provider': 'dashscope',
            'ai_model': 'qwen-turbo',
            'ai_api_key': 'sk-dash-first',
        })
        assert response.status_code == 200
        saved = list_user_ai_providers(test_user['id'])
        assert len(saved) == 2
        assert {item['provider'] for item in saved} == {'moonshot', 'dashscope'}
        assert get_user_ai_config(test_user['id'])['ai_api_key'] == 'sk-dash-first'

        response = client.post('/admin/ai/configure', json={
            'ai_api_key': 'sk-dash-second',
        })
        assert response.status_code == 200
        assert len(list_user_ai_providers(test_user['id'])) == 2
        assert get_user_ai_config(test_user['id'])['ai_api_key'] == 'sk-dash-second'

        # 切回已保存的 moonshot 时保留它原来的密钥
        response = client.post('/admin/ai/configure', json={
            'ai_provider': 'moonshot', 'ai_model': 'moonshot-v1-8k',
        })
        assert response.status_code == 200
        assert get_user_ai_config(test_user['id'])['ai_api_key'] == 'sk-moon'

    def test_inactive_saved_config_blocks_catalog_delete(self, test_user, temp_db):
        provider_id = _create_custom_provider()
        model_pk = _create_custom_model(provider_id, is_default=True)
        user_id = test_user['id']
        save_user_ai_provider(
            user_id, 'dashscope', 'qwen-turbo', api_key='sk-dash', activate=True
        )
        save_user_ai_provider(
            user_id, 'moonshot', 'moonshot-v1-8k', api_key='sk-moon', activate=False
        )

        with pytest.raises(CatalogError):
            delete_model(model_pk)
        with pytest.raises(CatalogError):
            delete_provider(provider_id)

    def test_migration_copies_legacy_config_once(self, tmp_path, monkeypatch):
        import backend.config as config
        from backend.migrations.migrate_user_ai_providers import migrate
        from backend.utils.sqlite_schema import table_exists

        db_path = tmp_path / 'legacy_ai.db'
        conn = sqlite3.connect(db_path)
        conn.executescript('''
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ai_provider TEXT DEFAULT 'dashscope',
                ai_api_key TEXT,
                ai_model TEXT DEFAULT 'qwen-turbo',
                ai_base_url TEXT
            );
            INSERT INTO users (id, ai_provider, ai_api_key, ai_model, ai_base_url)
            VALUES
                (1, 'dashscope', 'sk-legacy-key', 'qwen-turbo', NULL),
                (2, 'dashscope', NULL, 'qwen-turbo', NULL),
                (3, 'deepseek', NULL, 'deepseek-flash', NULL),
                (4, 'custom', NULL, 'custom-model', 'https://api.example.com/v1');
        ''')
        conn.commit()
        conn.close()
        monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

        migrate()
        migrate()

        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            assert table_exists(conn, 'user_ai_providers')
            rows = conn.execute(
                'SELECT user_id, provider, api_key, model, base_url, is_active '
                'FROM user_ai_providers ORDER BY user_id'
            ).fetchall()
            assert [(r['user_id'], r['provider'], r['model'], r['is_active']) for r in rows] == [
                (1, 'dashscope', 'qwen-turbo', 1),
                (3, 'deepseek', 'deepseek-flash', 1),
                (4, 'custom', 'custom-model', 1),
            ]
            assert rows[0]['api_key'] == 'sk-legacy-key'
            assert rows[2]['base_url'] == 'https://api.example.com/v1'
            indexes = {
                row[1] for row in conn.execute(
                    'PRAGMA index_list(user_ai_providers)'
                ).fetchall()
            }
            assert 'idx_user_ai_providers_user' in indexes
            assert 'idx_user_ai_providers_active' in indexes
        finally:
            conn.close()

def test_companion_chat_model_resolves_saved_provider(test_user, temp_db, monkeypatch):
    from types import SimpleNamespace
    provider_id = _create_custom_provider('moonshot')
    _create_custom_model(provider_id, 'moon-model', is_default=True)
    user_id = test_user['id']
    save_user_ai_provider(
        user_id, 'deepseek', 'deepseek-flash', api_key='sk-deep', activate=True
    )
    save_user_ai_provider(
        user_id, 'moonshot', 'moon-model', api_key='sk-moon',
        base_url='https://9.9.9.9/v1', activate=False
    )
    from backend.models import update_companion_settings
    update_companion_settings(user_id, enabled=True, chat_model='moon-model')

    captured = []

    def fake_create_provider(cls, provider_name, api_key, model, base_url=None, **kwargs):
        captured.append((provider_name, api_key, model, base_url))
        return SimpleNamespace(provider=provider_name, model=model, base_url=base_url)

    from backend.ai_services.companion import common as companion_common
    monkeypatch.setattr(
        companion_common.TagGenerator, 'create_provider',
        classmethod(fake_create_provider),
    )

    provider = companion_common.create_companion_provider(user_id, use_chat_model=True)
    assert provider.provider == 'moonshot'
    assert provider.model == 'moon-model'
    assert captured[-1] == ('moonshot', 'sk-moon', 'moon-model', 'https://9.9.9.9/v1')

    resolved = companion_common.resolve_provider_for_model(user_id, 'moon-model')
    assert resolved.provider == 'moonshot'
    assert captured[-1] == ('moonshot', 'sk-moon', 'moon-model', 'https://9.9.9.9/v1')

    # 未匹配到已保存配置时沿用当前生效供应商，只覆盖模型名
    fallback = companion_common.resolve_provider_for_model(user_id, 'unknown-model')
    assert fallback.provider == 'deepseek'
    assert fallback.model == 'unknown-model'
    assert captured[-1] == ('deepseek', 'sk-deep', 'deepseek-flash', None)


class TestProviderKeyAndModelSelection:
    """密钥按供应商保存，模型单独选择；切换模型不重复配置密钥。"""

    def test_add_provider_with_key_only_uses_default_model(self, client, test_user, temp_db):
        from backend.models import get_provider
        _login(client, test_user)
        response = client.post('/admin/ai/providers', json={
            'provider': 'deepseek',
            'api_key': 'sk-deep-only',
            'activate': True,
        })
        assert response.status_code == 200
        body = response.get_json()
        assert body['success'] is True
        assert body['active'] is True

        config = get_user_ai_config(test_user['id'])
        assert config['ai_provider'] == 'deepseek'
        assert config['ai_model'] == get_provider('deepseek')['default_model']
        assert config['ai_api_key'] == 'sk-deep-only'
        saved = list_user_ai_providers(test_user['id'])
        assert len(saved) == 1
        assert saved[0]['has_api_key'] is True
        assert saved[0]['has_model'] is True

    def test_custom_provider_saves_key_first_then_selects_model(
            self, client, test_user, temp_db):
        _login(client, test_user)
        response = client.post('/admin/ai/providers', json={
            'provider': 'custom',
            'api_key': 'sk-custom-key',
            'base_url': PUBLIC_BASE_URL,
            'activate': True,
        })
        assert response.status_code == 200
        body = response.get_json()
        assert body['active'] is False
        config_id = body['id']
        saved = get_user_ai_provider(test_user['id'], config_id)
        assert saved['model'] == ''
        assert saved['has_model'] is False
        assert saved['has_api_key'] is True

        # 未选模型时不激活、不测试
        assert client.post(f'/admin/ai/providers/{config_id}/activate').status_code == 400
        test_resp = client.post(f'/admin/ai/providers/{config_id}/test')
        assert test_resp.status_code == 400
        assert '选择模型' in test_resp.get_json()['message']

        page = client.get('/admin/ai/configure').get_data(as_text=True)
        assert '未选择模型' in page

        response = client.post(f'/admin/ai/providers/{config_id}/model', json={
            'model': 'my-custom-model',
            'activate': True,
        })
        assert response.status_code == 200
        body = response.get_json()
        assert body['success'] is True
        assert body['model'] == 'my-custom-model'
        assert body['active'] is True

        config = get_user_ai_config(test_user['id'])
        assert config['ai_provider'] == 'custom'
        assert config['ai_model'] == 'my-custom-model'
        assert config['ai_api_key'] == 'sk-custom-key'
        assert config['ai_base_url'] == PUBLIC_BASE_URL

    def test_switch_model_keeps_key_and_base_url(self, client, test_user, temp_db):
        _login(client, test_user)
        # 先添加另一个当前生效的供应商
        first = client.post('/admin/ai/providers', json={
            'provider': 'deepseek', 'api_key': 'sk-deep-active',
        }).get_json()['id']
        custom = client.post('/admin/ai/providers', json={
            'provider': 'custom',
            'api_key': 'sk-custom-keep',
            'base_url': PUBLIC_BASE_URL,
        }).get_json()['id']
        assert get_user_ai_config(test_user['id'])['ai_provider'] == 'deepseek'

        # 保存模型但不切换当前使用
        response = client.post(f'/admin/ai/providers/{custom}/model', json={
            'model': 'model-a', 'activate': False,
        })
        assert response.status_code == 200
        assert response.get_json()['active'] is False
        saved = get_user_ai_provider(test_user['id'], custom)
        assert saved['model'] == 'model-a'
        assert saved['is_active'] is False
        assert get_user_ai_config(test_user['id'])['ai_provider'] == 'deepseek'

        # 同一供应商换模型并切换为当前使用，密钥和 Base URL 原样保留
        response = client.post(f'/admin/ai/providers/{custom}/model', json={
            'model': 'model-b', 'activate': True,
        })
        assert response.status_code == 200
        assert response.get_json()['active'] is True
        config = get_user_ai_config(test_user['id'])
        assert config['ai_provider'] == 'custom'
        assert config['ai_model'] == 'model-b'
        assert config['ai_api_key'] == 'sk-custom-keep'
        assert config['ai_base_url'] == PUBLIC_BASE_URL
        assert get_user_ai_provider(test_user['id'], first)['is_active'] is False
        stored_keys = _assert_keys_encrypted(test_user['id'])
        assert if_any_secret_in(stored_keys, 'sk-custom-keep') is False

    def test_model_update_validation_and_cross_user(self, client, test_user, temp_db):
        _login(client, test_user)
        config_id = client.post('/admin/ai/providers', json={
            'provider': 'deepseek', 'api_key': 'sk-deep',
        }).get_json()['id']

        bad_model = client.post(f'/admin/ai/providers/{config_id}/model', json={
            'model': 'does-not-exist',
        })
        assert bad_model.status_code == 400
        assert '模型' in bad_model.get_json()['error']
        assert get_user_ai_provider(test_user['id'], config_id)['has_model'] is True

        from backend.models import get_provider
        empty_model = client.post(f'/admin/ai/providers/{config_id}/model', json={
            'model': '',
        })
        assert empty_model.status_code == 200
        assert empty_model.get_json()['model'] == get_provider('deepseek')['default_model']

        # 停用供应商不允许切换模型
        frozen_id = _create_custom_provider('frozen-model-provider', enabled=False)
        _create_custom_model(frozen_id, 'frozen-model')
        from backend.models import save_user_ai_provider as save_cfg
        frozen_cfg = save_cfg(
            test_user['id'], 'frozen-model-provider', 'frozen-model',
            api_key='sk-frozen', activate=False,
        )['id']
        disabled = client.post(f'/admin/ai/providers/{frozen_cfg}/model', json={
            'model': 'frozen-model',
            'activate': False,
        })
        assert disabled.status_code == 400
        assert '已停用' in disabled.get_json()['error']

        # 跨用户越权
        from werkzeug.security import generate_password_hash
        other_id = create_user('model_other', generate_password_hash('OtherPass123!'))
        assert get_user_by_id(other_id)
        client.post('/logout')
        _login(client, {'username': 'model_other', 'password': 'OtherPass123!'})
        assert client.post(f'/admin/ai/providers/{config_id}/model', json={
            'model': 'deepseek-flash',
        }).status_code == 404

    def test_page_has_separate_provider_key_and_model_sections(
            self, client, test_user, temp_db):
        _login(client, test_user)
        client.post('/admin/ai/providers', json={
            'provider': 'deepseek', 'api_key': 'sk-deep-page',
        })
        page = client.get('/admin/ai/configure').get_data(as_text=True)
        assert '添加供应商密钥' not in page
        assert '+ 添加供应商' in page
        assert 'data-action="open-provider-dialog"' in page
        assert 'id="providerDialog"' in page
        assert 'id="providerDialogTitle"' in page
        assert 'data-action="edit-config"' in page
        assert '选择模型' in page
        assert 'id="modelConfigSelect"' in page
        assert 'id="aiModel"' in page
        assert 'id="aiModelCustom"' in page
        assert 'data-action="save-provider-model"' in page
        # 供应商编辑弹窗中只配置密钥/Base URL，不包含模型字段
        provider_form = page.split('<dialog id="providerDialog"', 1)[1].split('</dialog>', 1)[0]
        assert 'id="baseUrlItem"' in provider_form
        assert 'id="apiKey"' in provider_form
        assert 'id="aiModel"' not in provider_form
        assert 'id="aiModelCustom"' not in provider_form
        assert 'sk-deep-page' not in page


def if_any_secret_in(values, secret):
    return any(secret in (value or '') for value in values)
