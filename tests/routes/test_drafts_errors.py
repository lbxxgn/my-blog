"""草稿 API 的失败与边界分支（模型层已打桩）。"""

import pytest

from backend.routes import drafts as draft_routes

pytestmark = pytest.mark.integration


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _patch(monkeypatch, name, value):
    monkeypatch.setattr(draft_routes, name, value)


def _boom(*args, **kwargs):
    raise RuntimeError('db down')


class TestSaveDraft:

    def test_model_failure_returns_500(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'save_draft', lambda **kwargs: {'success': False, 'error': 'conflict'})
        _login(client, test_user)

        response = client.post('/api/drafts', json={'post_id': 1, 'title': 'T', 'content': 'C'})

        assert response.status_code == 500
        assert response.get_json()['error'] == 'conflict'

    def test_exception_is_wrapped(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'save_draft', _boom)
        _login(client, test_user)

        response = client.post('/api/drafts', json={'post_id': 1, 'title': 'T'})

        assert response.status_code == 500
        assert response.get_json()['success'] is False


class TestListDrafts:

    def test_exception_is_wrapped(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'get_drafts', _boom)
        _login(client, test_user)

        assert client.get('/api/drafts').status_code == 500


class TestSingleDraft:

    def test_missing_draft_returns_404(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'get_draft', lambda *a, **k: None)
        _login(client, test_user)

        response = client.get('/api/drafts/1')

        assert response.status_code == 404
        assert response.get_json()['error'] == '草稿不存在'

    def test_exception_is_wrapped(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'get_draft', _boom)
        _login(client, test_user)

        assert client.get('/api/drafts/1').status_code == 500


class TestUpdateDraft:

    def test_missing_draft_returns_404(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'get_draft', lambda *a, **k: None)
        _login(client, test_user)

        assert client.put('/api/drafts/1', json={'title': 'x'}).status_code == 404

    def test_failed_update_returns_404(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'get_draft', lambda *a, **k: {'id': 1, 'title': 'old'})
        _patch(monkeypatch, 'update_draft', lambda **kwargs: None)
        _login(client, test_user)

        response = client.put('/api/drafts/1', json={'title': 'new'})

        assert response.status_code == 404
        assert response.get_json()['error'] == '草稿不存在'

    def test_exception_is_wrapped(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'get_draft', _boom)
        _login(client, test_user)

        assert client.put('/api/drafts/1', json={'title': 'x'}).status_code == 500


class TestResolveConflict:

    def test_missing_draft_returns_404(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'get_draft', lambda *a, **k: None)
        _login(client, test_user)

        response = client.post('/api/drafts/resolve', json={
            'resolution': 'use_client', 'draft_id': 1,
        })

        assert response.status_code == 404

    def test_use_client_writes_content_back(self, client, test_user, monkeypatch):
        captured = {}
        _patch(monkeypatch, 'get_draft',
               lambda *a, **k: {'id': 1, 'title': 'T', 'content': 'server'})
        _patch(monkeypatch, 'update_draft',
               lambda **kwargs: captured.update(kwargs) or {'id': 1, 'content': kwargs['content']})
        _login(client, test_user)

        body = client.post('/api/drafts/resolve', json={
            'resolution': 'use_client', 'draft_id': 1, 'client_content': 'client text',
        }).get_json()

        assert body['success'] is True
        assert captured['content'] == 'client text'

    def test_use_server_returns_existing_draft(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'get_draft', lambda *a, **k: {'id': 1, 'content': 'server'})
        _login(client, test_user)

        body = client.post('/api/drafts/resolve', json={
            'resolution': 'use_server', 'draft_id': 1, 'client_content': 'client',
        }).get_json()

        assert body['draft']['content'] == 'server'

    def test_legacy_conflict_payload_success(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'resolve_conflict',
               lambda **kwargs: {'success': True, 'draft': {'id': 2}})
        _login(client, test_user)

        body = client.post('/api/drafts/resolve', json={
            'conflict_draft_id': 1, 'current_draft_id': 2, 'action': 'merge',
        }).get_json()

        assert body['success'] is True

    def test_legacy_conflict_payload_failure(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'resolve_conflict',
               lambda **kwargs: {'success': False, 'error': 'bad action'})
        _login(client, test_user)

        response = client.post('/api/drafts/resolve', json={
            'conflict_draft_id': 1, 'current_draft_id': 2, 'action': 'merge',
        })

        assert response.status_code == 500
        assert response.get_json()['error'] == 'bad action'

    def test_exception_is_wrapped(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'resolve_conflict', _boom)
        _login(client, test_user)

        assert client.post('/api/drafts/resolve', json={
            'conflict_draft_id': 1, 'current_draft_id': 2, 'action': 'merge',
        }).status_code == 500


class TestDeleteDraft:

    def test_failure_returns_500(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'delete_draft', lambda *a, **k: {'success': False, 'error': 'nope'})
        _login(client, test_user)

        response = client.delete('/api/drafts/1')

        assert response.status_code == 500
        assert response.get_json()['error'] == 'nope'

    def test_exception_is_wrapped(self, client, test_user, monkeypatch):
        _patch(monkeypatch, 'delete_draft', _boom)
        _login(client, test_user)

        assert client.delete('/api/drafts/1').status_code == 500
