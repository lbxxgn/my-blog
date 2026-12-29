"""供应商级 API 密钥与模型选择测试。

设计约定：
- API 密钥统一配置在「AI 供应商」的新增/编辑供应商入口（ai_providers.api_key），加密存储。
- 一个供应商一份密钥，该供应商下的模型共用；个人仍可在 AI 设置页填写覆盖密钥（可选）。
- AI 设置页只负责选择当前供应商与模型，不再单独提供「添加供应商」流程。
"""

import pytest

from backend.ai_services import TagGenerator
from backend.services.companion.llm import common as companion_common
from backend.models import (
    create_model,
    create_provider,
    get_catalog,
    get_provider,
    get_provider_api_key,
    get_user_ai_config,
    update_user_ai_config,
)
from backend.utils.secret_box import is_encrypted
from backend.models.db import get_db_context

pytestmark = pytest.mark.integration

PUBLIC_BASE_URL = 'https://8.8.8.8/v1'
CATALOG_KEY = 'sk-catalog-secret-123456'
PERSONAL_KEY = 'sk-personal-override-999999'


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _create_catalog_provider(slug='moonshot', name='Moonshot', **overrides):
    payload = {
        'slug': slug,
        'name': name,
        'driver': 'openai_compatible',
        'base_url': PUBLIC_BASE_URL,
        'currency': 'CNY',
        'enabled': True,
        'allow_custom_model': False,
        'requires_base_url': False,
        'sort_order': 50,
    }
    payload.update(overrides)
    provider_pk = create_provider(payload)
    create_model({
        'provider_id': provider_pk,
        'model_id': f'{slug}-model-1',
        'display_name': f'{slug} 模型1',
        'enabled': True,
        'is_default': True,
    })
    create_model({
        'provider_id': provider_pk,
        'model_id': f'{slug}-model-2',
        'display_name': f'{slug} 模型2',
        'enabled': True,
        'is_default': False,
    })
    return provider_pk


def _select_model(user_id, provider, model, **extra):
    payload = {'ai_provider': provider, 'ai_model': model}
    payload.update(extra)
    return update_user_ai_config(user_id, payload)


class TestProviderDialogApiKeyField:
    def test_list_page_has_key_column_and_dialog_key_input(self, client, test_admin_user, temp_db):
        _login(client, test_admin_user)
        html = client.get('/admin/ai/catalog').get_data(as_text=True)

        assert 'API 密钥' in html
        assert 'id="providerApiKey"' in html
        assert 'providerClearApiKey' in html
        assert '新增模型' not in html
        # 列表去掉「币种」列（弹窗内币种字段仍保留）
        assert '<th>币种</th>' not in html
        assert 'id="providerCurrency"' in html

    def test_detail_page_edit_dialog_has_key_input_and_never_leaks_key(
            self, client, test_admin_user, temp_db):
        pk = _create_catalog_provider(api_key=CATALOG_KEY)
        _login(client, test_admin_user)

        resp = client.get(f'/admin/ai/catalog/providers/{pk}')
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert 'id="providerApiKey"' in html
        assert '已配置' in html
        assert CATALOG_KEY not in html

    def test_ai_settings_page_is_simple_selector_without_add_provider_flow(
            self, client, test_admin_user, temp_db):
        _login(client, test_admin_user)
        html = client.get('/admin/ai/configure').get_data(as_text=True)

        assert '管理提供商与模型' in html
        assert '/admin/ai/catalog' in html
        assert 'id="aiProvider"' in html
        assert 'id="aiModel"' in html
        # 已移除用户误加的卡片管理、添加供应商按钮和独立弹窗
        assert 'id="providerDialog"' not in html
        assert 'open-provider-dialog' not in html
        assert 'id="savedConfigs"' not in html
        assert '+ 添加供应商' not in html
        assert CATALOG_KEY not in html

    def test_settings_page_html_does_not_contain_catalog_key(
            self, client, test_user, temp_db):
        _create_catalog_provider(slug='moonkey', api_key=CATALOG_KEY)
        update_user_ai_config(test_user['id'], {'ai_provider': 'moonkey'})
        _login(client, test_user)
        html = client.get('/admin/ai/configure').get_data(as_text=True)
        assert CATALOG_KEY not in html
        assert '已配置密钥' in html


class TestCatalogProviderApiKeyStorage:
    def test_create_and_update_provider_encrypts_key(self, client, test_admin_user, temp_db):
        _login(client, test_admin_user)
        resp = client.post('/admin/ai/catalog/providers', json={
            'slug': 'openrouter-like',
            'name': 'OpenRouter Like',
            'driver': 'openai_compatible',
            'base_url': PUBLIC_BASE_URL,
            'api_key': CATALOG_KEY,
        })
        assert resp.status_code == 200, resp.get_json()
        pk = resp.get_json()['id']

        with get_db_context() as conn:
            row = conn.execute(
                'SELECT api_key FROM ai_providers WHERE id = ?', (pk,)
            ).fetchone()
        assert row['api_key'] and is_encrypted(row['api_key'])
        assert CATALOG_KEY not in row['api_key']
        assert get_provider_api_key('openrouter-like') == CATALOG_KEY

        # 列表数据接口只暴露脱敏信息
        data = client.get('/admin/ai/catalog/data').get_json()['data']
        item = next(p for p in data if p['slug'] == 'openrouter-like')
        assert item['has_api_key'] is True
        assert item['api_key_masked'].endswith('3456')
        assert CATALOG_KEY not in str(data)

        # 留空更新不改原密钥
        resp2 = client.put(f'/admin/ai/catalog/providers/{pk}', json={
            'name': '新名字', 'api_key': '',
        })
        assert resp2.status_code == 200
        assert get_provider_api_key('openrouter-like') == CATALOG_KEY

        # 仅传新密钥即可覆盖（不需要其它字段）
        resp3 = client.put(f'/admin/ai/catalog/providers/{pk}', json={
            'api_key': 'sk-new-key-7777',
        })
        assert resp3.status_code == 200
        assert get_provider_api_key('openrouter-like') == 'sk-new-key-7777'

        # 显式清除
        resp4 = client.put(f'/admin/ai/catalog/providers/{pk}', json={
            'api_key': '', 'clear_api_key': True,
        })
        assert resp4.status_code == 200
        assert get_provider_api_key('openrouter-like') is None

    def test_create_provider_without_key_still_allowed(self, client, test_admin_user, temp_db):
        _login(client, test_admin_user)
        resp = client.post('/admin/ai/catalog/providers', json={
            'slug': 'no-key-yet',
            'name': 'No Key Yet',
            'driver': 'openai_compatible',
            'base_url': PUBLIC_BASE_URL,
        })
        assert resp.status_code == 200
        item = next(p for p in get_catalog() if p['slug'] == 'no-key-yet')
        assert item['has_api_key'] is False

    def test_non_admin_cannot_set_provider_key_via_catalog_routes(
            self, client, test_user, temp_db):
        pk = _create_catalog_provider(slug='protected')
        _login(client, test_user)

        r1 = client.post('/admin/ai/catalog/providers', json={
            'slug': 'hacker-prov', 'name': 'Hack', 'driver': 'openai_compatible',
            'base_url': PUBLIC_BASE_URL, 'api_key': CATALOG_KEY,
        })
        assert r1.status_code in (302, 401, 403)
        assert r1.status_code != 200

        r2 = client.put(f'/admin/ai/catalog/providers/{pk}', json={'api_key': CATALOG_KEY})
        assert r2.status_code in (302, 401, 403)
        assert r2.status_code != 200
        assert get_provider_api_key('protected') is None


class TestRuntimeResolutionWithCatalogKey:
    def test_select_model_without_personal_key_uses_provider_catalog_key(
            self, client, test_user, temp_db):
        _create_catalog_provider(slug='kimi', name='Kimi', api_key=CATALOG_KEY)
        _login(client, test_user)

        resp = client.post('/admin/ai/configure', json={
            'ai_provider': 'kimi',
            'ai_model': 'kimi-model-2',
        })
        assert resp.status_code == 200, resp.get_json()

        cfg = get_user_ai_config(test_user['id'])
        assert cfg['ai_provider'] == 'kimi'
        assert cfg['ai_model'] == 'kimi-model-2'
        assert cfg['ai_api_key'] == CATALOG_KEY

        provider = TagGenerator.create_provider(
            cfg['ai_provider'], cfg['ai_api_key'], cfg['ai_model'], base_url=cfg['ai_base_url']
        )
        assert provider.model == 'kimi-model-2'
        assert getattr(provider.client, 'api_key', None) == CATALOG_KEY

    def test_personal_override_key_takes_precedence_and_can_be_cleared(
            self, client, test_user, temp_db):
        _create_catalog_provider(slug='glm', api_key=CATALOG_KEY)
        _login(client, test_user)

        r1 = client.post('/admin/ai/configure', json={
            'ai_provider': 'glm', 'ai_model': 'glm-model-1', 'ai_api_key': PERSONAL_KEY,
        })
        assert r1.status_code == 200
        assert get_user_ai_config(test_user['id'])['ai_api_key'] == PERSONAL_KEY

        # 再次保存模型留空个人密钥，不覆盖个人已存密钥
        r2 = client.post('/admin/ai/configure', json={
            'ai_provider': 'glm', 'ai_model': 'glm-model-2', 'ai_api_key': '',
        })
        assert r2.status_code == 200
        cfg2 = get_user_ai_config(test_user['id'])
        assert cfg2['ai_model'] == 'glm-model-2'
        assert cfg2['ai_api_key'] == PERSONAL_KEY

        # 清除个人覆盖密钥后回退目录密钥
        r3 = client.post('/admin/ai/configure', json={
            'clear_ai_api_key': True,
        })
        assert r3.status_code == 200
        assert get_user_ai_config(test_user['id'])['ai_api_key'] == CATALOG_KEY

    def test_switching_provider_clears_old_personal_key_and_uses_new_catalog_key(
            self, client, test_user, temp_db):
        _create_catalog_provider(slug='prov-a', api_key='sk-key-a-1111')
        _create_catalog_provider(slug='prov-b', api_key='sk-key-b-2222')
        _login(client, test_user)

        client.post('/admin/ai/configure', json={
            'ai_provider': 'prov-a', 'ai_model': 'prov-a-model-1', 'ai_api_key': PERSONAL_KEY,
        })
        assert get_user_ai_config(test_user['id'])['ai_api_key'] == PERSONAL_KEY

        r = client.post('/admin/ai/configure', json={
            'ai_provider': 'prov-b', 'ai_model': 'prov-b-model-1',
        })
        assert r.status_code == 200
        cfg = get_user_ai_config(test_user['id'])
        assert cfg['ai_provider'] == 'prov-b'
        assert cfg['ai_api_key'] == 'sk-key-b-2222'

    def test_legacy_user_with_only_users_snapshot_still_works(self, temp_db, test_user):
        _create_catalog_provider(slug='legacy-prov', api_key=CATALOG_KEY)
        update_user_ai_config(test_user['id'], {
            'ai_provider': 'legacy-prov', 'ai_model': 'legacy-prov-model-1',
        })
        cfg = get_user_ai_config(test_user['id'])
        assert cfg['ai_api_key'] == CATALOG_KEY

    def test_requires_base_url_provider_uses_catalog_base_url_and_key(self, temp_db, test_user):
        pk = create_provider({
            'slug': 'self-hosted',
            'name': 'Self Hosted',
            'driver': 'openai_compatible',
            'base_url': PUBLIC_BASE_URL,
            'requires_base_url': True,
            'api_key': CATALOG_KEY,
        })
        create_model({'provider_id': pk, 'model_id': 'local-model', 'enabled': True, 'is_default': True})
        # 目录模型 base_url 由目录管理；用户只需选模型（表单会带出目录地址）
        provider = TagGenerator.create_provider('self-hosted', CATALOG_KEY, 'local-model')
        assert str(provider.client.base_url).rstrip('/') == PUBLIC_BASE_URL

    def test_test_connection_route_uses_catalog_key_when_form_key_blank(
            self, client, test_user, temp_db, monkeypatch):
        _create_catalog_provider(slug='testprov', api_key=CATALOG_KEY)
        captured = {}
        monkeypatch.setattr(
            TagGenerator, 'test_user_config',
            classmethod(lambda cls, cfg: captured.update(cfg) or {'success': True, 'message': 'ok'}),
        )
        _login(client, test_user)
        resp = client.post('/admin/ai/test', json={
            'ai_provider': 'testprov', 'ai_model': 'testprov-model-1',
        })
        assert resp.status_code == 200
        assert captured['ai_api_key'] == CATALOG_KEY
        assert captured['ai_model'] == 'testprov-model-1'

    def test_companion_provider_works_with_catalog_key_without_personal_key(
            self, temp_db, test_user):
        _create_catalog_provider(slug='compprov', api_key=CATALOG_KEY)
        update_user_ai_config(test_user['id'], {
            'ai_tag_generation_enabled': True,
            'ai_provider': 'compprov',
            'ai_model': 'compprov-model-1',
        })
        provider = companion_common.create_companion_provider(test_user['id'])
        assert provider is not None
        assert provider.model == 'compprov-model-1'

    def test_companion_resolves_model_from_other_catalog_provider_with_catalog_key(
            self, temp_db, test_user, monkeypatch):
        _create_catalog_provider(slug='mainprov', api_key='sk-main-1234')
        _create_catalog_provider(slug='otherprov', api_key='sk-other-5678')
        update_user_ai_config(test_user['id'], {
            'ai_tag_generation_enabled': True,
            'ai_provider': 'mainprov',
            'ai_model': 'mainprov-model-1',
        })
        created = []
        orig = companion_common.TagGenerator.create_provider

        def spy(provider_name, api_key, model=None, base_url=None):
            p = orig(provider_name, api_key, model, base_url)
            created.append((provider_name, api_key, model))
            return p

        monkeypatch.setattr(companion_common.TagGenerator, 'create_provider', staticmethod(spy))
        resolved = companion_common.resolve_provider_for_model(
            test_user['id'], 'otherprov-model-2')

        assert resolved.model == 'otherprov-model-2'
        assert created and created[-1][0] == 'otherprov'
        assert created[-1][1] == 'sk-other-5678'


class TestCleanupAndMigrations:
    def test_old_user_provider_crud_routes_removed(self, client, test_user, temp_db):
        _login(client, test_user)
        assert client.post('/admin/ai/providers', json={}).status_code == 404
        assert client.post('/admin/ai/providers/1/activate', json={}).status_code == 404

    def test_migrations_030_and_031_apply_and_are_idempotent(self, temp_db):
        from backend.migrations.migrate_ai_provider_api_key import migrate as m030
        from backend.migrations.migrate_drop_user_ai_providers import migrate as m031

        m030()
        m030()
        m031()
        m031()

        with get_db_context() as conn:
            cols = {r['name'] for r in conn.execute('PRAGMA table_info(ai_providers)').fetchall()}
            tables = {r['name'] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()}
        assert 'api_key' in cols
        assert 'user_ai_providers' not in tables

    def test_provider_api_key_helper_exported(self):
        from backend import models
        assert callable(models.get_provider_api_key)


class TestRemoveCustomBuiltinProvider:
    def test_custom_not_in_default_catalog_and_catalog_page(
            self, client, test_admin_user, temp_db):
        from backend.ai_services.provider_defaults import DEFAULT_CATALOG

        assert 'custom' not in [p['slug'] for p in DEFAULT_CATALOG]
        _login(client, test_admin_user)
        html = client.get('/admin/ai/catalog').get_data(as_text=True)
        assert '自定义 (OpenAI 兼容)' not in html

    def test_migration_032_removes_existing_custom_and_resets_users(self, temp_db, test_user):
        from backend.migrations.migrate_remove_custom_provider import migrate as m032
        from backend.migrations.migrate_remove_custom_provider import migrate as m032_again
        from backend.models import update_user_ai_config

        # 模拟旧库中仍存在 custom 内置供应商
        pk = create_provider({
            'slug': 'custom',
            'name': '自定义 (OpenAI 兼容)',
            'driver': 'openai_compatible',
            'base_url': PUBLIC_BASE_URL,
            'requires_base_url': True,
        })
        with get_db_context() as conn:
            conn.execute('UPDATE ai_providers SET is_builtin = 1 WHERE id = ?', (pk,))
        update_user_ai_config(test_user['id'], {'ai_provider': 'custom', 'ai_model': 'gpt-x'})

        m032()
        m032_again()  # 幂等

        assert get_provider('custom') is None
        with get_db_context() as conn:
            user_row = conn.execute(
                'SELECT ai_provider FROM users WHERE id = ?', (test_user['id'],)
            ).fetchone()
        assert user_row['ai_provider'] == 'dashscope'
