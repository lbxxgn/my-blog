"""批量操作路由的校验、权限与数据库异常分支。"""

import sqlite3

import pytest

from backend.models import create_post, get_post_by_id, get_post_tags
from backend.routes.admin import batch as batch_routes

pytestmark = pytest.mark.integration


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _post(user_id, title='Post'):
    return create_post(title, '<p>body</p>', False, None, user_id)


def _raise(exc):
    def _inner(*args, **kwargs):
        raise exc
    return _inner


class TestBatchCategory:

    def test_empty_selection_returns_400(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/batch-update-category', json={'post_ids': []})

        assert response.status_code == 400

    def test_empty_string_clears_category(self, client, test_user, temp_db):
        from backend.models import create_category

        category_id = create_category('Old Cat')
        post_id = create_post('Categorized', 'x', False, category_id, test_user['id'])
        _login(client, test_user)

        body = client.post('/admin/batch-update-category', json={
            'post_ids': [post_id], 'category_id': '',
        }).get_json()

        assert body['success'] is True
        assert get_post_by_id(post_id)['category_id'] is None

    def test_none_literal_clears_category(self, client, test_user, temp_db):
        from backend.models import create_category

        category_id = create_category('Old Cat 2')
        post_id = create_post('Categorized', 'x', False, category_id, test_user['id'])
        _login(client, test_user)

        client.post('/admin/batch-update-category', json={
            'post_ids': [post_id], 'category_id': 'none',
        })

        assert get_post_by_id(post_id)['category_id'] is None

    def test_moves_post_to_new_category(self, client, test_user, temp_db):
        from backend.models import create_category

        target = create_category('Target Cat')
        post_id = _post(test_user['id'])
        _login(client, test_user)

        body = client.post('/admin/batch-update-category', json={
            'post_ids': [post_id], 'category_id': target,
        }).get_json()

        assert '成功更新' in body['message']
        assert get_post_by_id(post_id)['category_id'] == target

    def test_sqlite_error_returns_500(self, client, test_user, monkeypatch):
        monkeypatch.setattr(batch_routes, 'normalize_post_ids',
                            _raise(sqlite3.OperationalError('locked')))
        _login(client, test_user)

        response = client.post('/admin/batch-update-category', json={'post_ids': [1]})

        assert response.status_code == 500
        assert '数据库操作失败' in response.get_json()['message']

    def test_unexpected_error_is_wrapped(self, client, test_user, monkeypatch):
        monkeypatch.setattr(batch_routes, 'normalize_post_ids',
                            _raise(RuntimeError('boom')))
        _login(client, test_user)

        assert client.post('/admin/batch-update-category',
                           json={'post_ids': [1]}).status_code == 500

    def test_foreign_posts_are_filtered_out(self, client, test_admin_user, test_user, temp_db):
        post_id = _post(test_admin_user['id'])
        _login(client, test_user)

        response = client.post('/admin/batch-update-category',
                               json={'post_ids': [post_id], 'category_id': ''})

        assert response.status_code == 403


class TestBatchDelete:

    def test_empty_selection_returns_400(self, client, test_user):
        _login(client, test_user)

        assert client.post('/admin/batch-delete', json={'post_ids': []}).status_code == 400

    def test_non_admin_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/admin/batch-delete', json={'post_ids': [1]})

        assert response.status_code == 403
        assert '只有管理员' in response.get_json()['message']

    def test_admin_soft_deletes_posts(self, client, test_admin_user, temp_db):
        post_id = _post(test_admin_user['id'])
        _login(client, test_admin_user)

        body = client.post('/admin/batch-delete', json={'post_ids': [post_id]}).get_json()

        assert body['success'] is True
        assert '移入回收站' in body['message']

    def test_partial_failure_message(self, client, test_admin_user, temp_db, monkeypatch):
        first = _post(test_admin_user['id'], 'First')
        second = _post(test_admin_user['id'], 'Second')

        def _flaky(post_id):
            if post_id == second:
                raise RuntimeError('locked')
            return True

        monkeypatch.setattr(batch_routes, 'soft_delete_post', _flaky)
        _login(client, test_admin_user)

        body = client.post('/admin/batch-delete', json={
            'post_ids': [first, second],
        }).get_json()

        assert body['success'] is True
        assert '部分成功: 1/2' in body['message']

    def test_total_failure_message(self, client, test_admin_user, temp_db, monkeypatch):
        monkeypatch.setattr(batch_routes, 'soft_delete_post',
                            _raise(sqlite3.OperationalError('locked')))
        _login(client, test_admin_user)

        body = client.post('/admin/batch-delete', json={'post_ids': [1]}).get_json()

        assert body['success'] is False
        assert body['message'].startswith('删除失败')

    def test_unexpected_error_is_wrapped(self, client, test_admin_user, monkeypatch):
        monkeypatch.setattr(batch_routes, 'get_request_data', _raise(RuntimeError('bad json')))
        _login(client, test_admin_user)

        assert client.post('/admin/batch-delete', json={}).status_code == 500


class TestBatchPublish:

    def test_empty_selection_returns_400(self, client, test_user):
        _login(client, test_user)

        assert client.post('/admin/batch-publish', json={'post_ids': []}).status_code == 400

    def test_publishes_with_string_flag(self, client, test_user, temp_db):
        post_id = _post(test_user['id'])
        _login(client, test_user)

        body = client.post('/admin/batch-publish', json={
            'post_ids': [post_id], 'publish': 'true',
        }).get_json()

        assert body['success'] is True
        assert get_post_by_id(post_id)['is_published'] == 1

    def test_unpublishes_via_action(self, client, test_user, temp_db):
        post_id = create_post('Published', 'x', True, None, test_user['id'])
        _login(client, test_user)

        body = client.post('/admin/batch-publish', json={
            'post_ids': [post_id], 'action': 'unpublish',
        }).get_json()

        assert '取消发布' in body['message']
        assert get_post_by_id(post_id)['is_published'] == 0

    def test_foreign_posts_are_filtered_out(self, client, test_admin_user, test_user, temp_db):
        post_id = _post(test_admin_user['id'])
        _login(client, test_user)

        assert client.post('/admin/batch-publish',
                           json={'post_ids': [post_id]}).status_code == 403

    def test_sqlite_error_returns_500(self, client, test_user, monkeypatch):
        monkeypatch.setattr(batch_routes, 'normalize_post_ids',
                            _raise(sqlite3.OperationalError('locked')))
        _login(client, test_user)

        assert client.post('/admin/batch-publish',
                           json={'post_ids': [1]}).status_code == 500

    def test_unexpected_error_is_wrapped(self, client, test_user, monkeypatch):
        monkeypatch.setattr(batch_routes, 'normalize_post_ids',
                            _raise(RuntimeError('boom')))
        _login(client, test_user)

        assert client.post('/admin/batch-publish', json={'post_ids': [1]}).status_code == 500


class TestBatchTags:

    def test_empty_selection_returns_400(self, client, test_user):
        _login(client, test_user)

        assert client.post('/admin/batch-add-tags', json={'post_ids': []}).status_code == 400

    def test_comma_string_tags_are_split(self, client, test_user, temp_db):
        post_id = _post(test_user['id'])
        _login(client, test_user)

        body = client.post('/admin/batch-add-tags', json={
            'post_ids': [post_id], 'tags': 'alpha, beta',
        }).get_json()

        assert body['success'] is True
        assert {tag['name'] for tag in get_post_tags(post_id)} == {'alpha', 'beta'}

    def test_tag_ids_are_resolved(self, client, test_user, temp_db):
        from backend.models import create_tag

        post_id = _post(test_user['id'])
        tag_id = create_tag('by-id')
        _login(client, test_user)

        body = client.post('/admin/batch-add-tags', json={
            'post_ids': [post_id], 'tag_ids': tag_id,
        }).get_json()

        assert body['success'] is True
        assert [tag['name'] for tag in get_post_tags(post_id)] == ['by-id']

    def test_missing_tags_returns_400(self, client, test_user, temp_db):
        post_id = _post(test_user['id'])
        _login(client, test_user)

        response = client.post('/admin/batch-add-tags', json={
            'post_ids': [post_id], 'tags': [],
        })

        assert response.status_code == 400
        assert response.get_json()['message'] == '未指定任何标签'

    def test_existing_tag_is_reused(self, client, test_user, temp_db):
        from backend.models import create_tag

        post_id = _post(test_user['id'])
        create_tag('reuse-me')
        _login(client, test_user)

        client.post('/admin/batch-add-tags', json={
            'post_ids': [post_id], 'tags': ['reuse-me'],
        })

        assert [tag['name'] for tag in get_post_tags(post_id)] == ['reuse-me']

    def test_sqlite_error_returns_500(self, client, test_user, monkeypatch):
        monkeypatch.setattr(batch_routes, 'normalize_post_ids',
                            _raise(sqlite3.OperationalError('locked')))
        _login(client, test_user)

        assert client.post('/admin/batch-add-tags',
                           json={'post_ids': [1], 'tags': ['a']}).status_code == 500

    def test_unexpected_error_is_wrapped(self, client, test_user, monkeypatch):
        monkeypatch.setattr(batch_routes, 'normalize_post_ids',
                            _raise(RuntimeError('boom')))
        _login(client, test_user)

        assert client.post('/admin/batch-add-tags',
                           json={'post_ids': [1], 'tags': ['a']}).status_code == 500


class TestBatchAccess:

    def test_empty_selection_returns_400(self, client, test_user):
        _login(client, test_user)

        assert client.post('/admin/batch-update-access',
                           json={'post_ids': []}).status_code == 400

    def test_invalid_access_level_is_rejected(self, client, test_user, temp_db):
        post_id = _post(test_user['id'])
        _login(client, test_user)

        response = client.post('/admin/batch-update-access', json={
            'post_ids': [post_id], 'access_level': 'secret',
        })

        assert response.status_code == 400
        assert response.get_json()['message'] == '无效的访问权限类型'

    def test_password_level_requires_password(self, client, test_user, temp_db):
        post_id = _post(test_user['id'])
        _login(client, test_user)

        response = client.post('/admin/batch-update-access', json={
            'post_ids': [post_id], 'access_level': 'password', 'access_password': '  ',
        })

        assert response.status_code == 400
        assert '非空密码' in response.get_json()['message']

    def test_password_level_stores_hash(self, client, test_user, temp_db):
        post_id = _post(test_user['id'])
        _login(client, test_user)

        body = client.post('/admin/batch-update-access', json={
            'post_ids': [post_id], 'access_level': 'password', 'password': 'pw123',
        }).get_json()

        assert '密码保护' in body['message']
        post = get_post_by_id(post_id)
        assert post['access_level'] == 'password'
        assert post['access_password'] != 'pw123'

    def test_public_level_clears_password(self, client, test_user, temp_db):
        post_id = create_post('Locked', 'x', False, None, test_user['id'],
                              access_level='password', access_password='pw')
        _login(client, test_user)

        body = client.post('/admin/batch-update-access', json={
            'post_ids': [post_id], 'access': 'public',
        }).get_json()

        assert '公开' in body['message']
        assert get_post_by_id(post_id)['access_password'] is None

    def test_foreign_posts_are_filtered_out(self, client, test_admin_user, test_user, temp_db):
        post_id = _post(test_admin_user['id'])
        _login(client, test_user)

        assert client.post('/admin/batch-update-access',
                           json={'post_ids': [post_id], 'access_level': 'public'}).status_code == 403

    def test_sqlite_error_returns_500(self, client, test_user, monkeypatch):
        monkeypatch.setattr(batch_routes, 'normalize_post_ids',
                            _raise(sqlite3.OperationalError('locked')))
        _login(client, test_user)

        assert client.post('/admin/batch-update-access',
                           json={'post_ids': [1], 'access_level': 'public'}).status_code == 500

    def test_unexpected_error_is_wrapped(self, client, test_user, monkeypatch):
        monkeypatch.setattr(batch_routes, 'normalize_post_ids',
                            _raise(RuntimeError('boom')))
        _login(client, test_user)

        assert client.post('/admin/batch-update-access',
                           json={'post_ids': [1], 'access_level': 'public'}).status_code == 500
