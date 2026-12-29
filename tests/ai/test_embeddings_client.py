"""Embedding 客户端与配置服务测试（不发起真实网络请求）。"""

import sqlite3

import pytest

from backend.ai_services import embeddings
from backend.models import get_db_context, update_user_ai_config

PUBLIC_BASE_URL = 'https://8.8.8.8/v1'


class TestGetEmbeddingConfig:

    def test_missing_user_id_returns_none(self):
        assert embeddings.get_embedding_config(None) is None
        assert embeddings.get_embedding_config(0) is None

    def test_missing_user_returns_none(self, temp_db):
        assert embeddings.get_embedding_config(99999) is None

    def test_missing_columns_are_treated_as_unconfigured(self, monkeypatch):
        class _Cursor:
            def execute(self, *args, **kwargs):
                raise sqlite3.OperationalError('no such column: ai_embedding_enabled')

        class _Conn:
            def cursor(self):
                return _Cursor()

        class _Context:
            def __enter__(self):
                return _Conn()

            def __exit__(self, *args):
                return False

        monkeypatch.setattr('backend.models.get_db_context', lambda: _Context())

        assert embeddings.get_embedding_config(1) is None

    def test_plaintext_key_is_upgraded_on_read(self, temp_db, test_user):
        with get_db_context() as conn:
            conn.execute('UPDATE users SET ai_embedding_api_key = ? WHERE id = ?',
                         ('plain-text-key', test_user['id']))

        config = embeddings.get_embedding_config(test_user['id'])

        assert config['api_key'] == 'plain-text-key'
        with get_db_context() as conn:
            stored = conn.execute('SELECT ai_embedding_api_key FROM users WHERE id = ?',
                                  (test_user['id'],)).fetchone()['ai_embedding_api_key']
        assert stored != 'plain-text-key'

    def test_defaults_are_applied(self, temp_db, test_user):
        config = embeddings.get_embedding_config(test_user['id'])

        assert config == {
            'enabled': False,
            'base_url': embeddings.DEFAULT_BASE_URL,
            'api_key': None,
            'model': embeddings.DEFAULT_MODEL,
        }


class TestUpdateEmbeddingConfig:

    def test_blank_api_key_alone_is_a_noop(self, temp_db, test_user):
        assert embeddings.update_embedding_config(
            test_user['id'], {'ai_embedding_api_key': '   '}) is False

    def test_blank_base_url_is_stored_as_null(self, temp_db, test_user):
        update_user_ai_config(test_user['id'], {'ai_provider': 'dashscope'})

        assert embeddings.update_embedding_config(
            test_user['id'], {'ai_embedding_base_url': '  '}) is True

        with get_db_context() as conn:
            row = conn.execute(
                'SELECT ai_embedding_base_url FROM users WHERE id = ?',
                (test_user['id'],),
            ).fetchone()
        assert row['ai_embedding_base_url'] is None

    def test_unknown_user_reports_failure(self, temp_db):
        assert embeddings.update_embedding_config(
            99999, {'ai_embedding_enabled': True}) is False

    def test_cache_reset_failure_is_swallowed(self, temp_db, test_user, monkeypatch):
        import backend.tasks.embedding_task as task_module

        monkeypatch.setattr(task_module, 'reset_enabled_cache',
                            lambda: (_ for _ in ()).throw(RuntimeError('cache error')))

        assert embeddings.update_embedding_config(
            test_user['id'], {'ai_embedding_enabled': True}) is True


class TestCreateEmbeddingClient:

    def test_missing_api_key_raises(self):
        with pytest.raises(ValueError, match='密钥未配置'):
            embeddings.create_embedding_client({'base_url': PUBLIC_BASE_URL})

    def test_private_base_url_is_rejected(self):
        from backend.ai_services.url_guard import UnsafeBaseUrlError

        with pytest.raises(UnsafeBaseUrlError):
            embeddings.create_embedding_client({
                'api_key': 'k', 'base_url': 'http://127.0.0.1:8080/v1',
            })

    def test_builds_openai_client_with_defaults(self, monkeypatch):
        import openai

        captured = {}

        def _fake_openai(**kwargs):
            captured.update(kwargs)
            return object()

        monkeypatch.setattr(openai, 'OpenAI', _fake_openai)

        client = embeddings.create_embedding_client({'api_key': 'k'})

        assert client is not None
        assert captured['api_key'] == 'k'
        assert captured['base_url'] == embeddings.DEFAULT_BASE_URL
        assert captured['timeout'] == embeddings.EMBEDDING_TIMEOUT
        assert captured['max_retries'] == embeddings.EMBEDDING_MAX_RETRIES

    def test_reuses_client_for_same_config(self, monkeypatch):
        import openai

        calls = []

        def _fake_openai(**kwargs):
            calls.append(kwargs)
            return type('Client', (), {})()

        monkeypatch.setattr(openai, 'OpenAI', _fake_openai)
        embeddings._client_cache.clear()

        c1 = embeddings.create_embedding_client({'api_key': 'k-pool'})
        c2 = embeddings.create_embedding_client({'api_key': 'k-pool'})
        c3 = embeddings.create_embedding_client({'api_key': 'k-other'})

        assert c1 is c2
        assert c1 is not c3
        assert len(calls) == 2
        embeddings._client_cache.clear()


class TestEmbedQueryText:

    def test_caches_identical_query_vector(self, monkeypatch):
        calls = []

        def _fake_embed(text, config):
            calls.append(text)
            return [0.1, 0.2]

        monkeypatch.setattr(embeddings, 'embed_text', _fake_embed)
        embeddings._query_cache.clear()
        cfg = {'api_key': 'k', 'model': 'm', 'base_url': PUBLIC_BASE_URL}

        v1 = embeddings.embed_query_text('相同的问题', cfg)
        v2 = embeddings.embed_query_text('相同的问题', cfg)
        v3 = embeddings.embed_query_text('另一个问题', cfg)

        assert v1 == v2 == v3
        assert len(calls) == 2
        embeddings._query_cache.clear()


class TestEmbedText:

    def test_uses_model_and_truncates_input(self, monkeypatch):
        captured = {}

        class _Embeddings:
            def create(self, **kwargs):
                captured.update(kwargs)
                return type('Resp', (), {
                    'data': [type('Item', (), {'embedding': [0.1, 0.2]})()],
                })()

        fake_client = type('Client', (), {'embeddings': _Embeddings()})()
        monkeypatch.setattr(embeddings, 'create_embedding_client', lambda config: fake_client)

        vector = embeddings.embed_text('x' * (embeddings.MAX_INPUT_CHARS + 100),
                                       {'api_key': 'k'})

        assert vector == [0.1, 0.2]
        assert captured['model'] == embeddings.DEFAULT_MODEL
        assert len(captured['input']) == embeddings.MAX_INPUT_CHARS

    def test_none_text_becomes_empty_string(self, monkeypatch):
        captured = {}

        class _Embeddings:
            def create(self, **kwargs):
                captured.update(kwargs)
                return type('Resp', (), {
                    'data': [type('Item', (), {'embedding': []})()],
                })()

        fake_client = type('Client', (), {'embeddings': _Embeddings()})()
        monkeypatch.setattr(embeddings, 'create_embedding_client', lambda config: fake_client)

        assert embeddings.embed_text(None, {'api_key': 'k', 'model': 'm'}) == []
        assert captured['input'] == ''
        assert captured['model'] == 'm'


class TestTestEmbeddingConnection:

    def test_missing_key(self):
        assert embeddings.test_embedding_connection(None) == {
            'success': False, 'message': '未配置 Embedding API 密钥',
        }

    def test_success_reports_model_and_dimension(self, monkeypatch):
        monkeypatch.setattr(embeddings, 'embed_text', lambda text, config: [0.0] * 1024)

        result = embeddings.test_embedding_connection({
            'api_key': 'k', 'model': 'my-model', 'base_url': PUBLIC_BASE_URL,
        })

        assert result['success'] is True
        assert 'my-model' in result['message']
        assert '1024' in result['message']

    def test_failure_is_reported(self, monkeypatch):
        monkeypatch.setattr(embeddings, 'embed_text',
                            lambda text, config: (_ for _ in ()).throw(RuntimeError('401')))

        result = embeddings.test_embedding_connection({'api_key': 'k'})

        assert result['success'] is False
        assert '401' in result['message']
