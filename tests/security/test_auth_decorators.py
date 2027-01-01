"""权限装饰器（auth_decorators）的直接单元测试。

用最小 Flask 应用挂载被测视图，覆盖匿名/登录/停用、角色校验、
文章归属，以及 API Key 与 JSON 请求的差异化响应。
"""

import pytest
from flask import Blueprint, Flask, session
from werkzeug.security import generate_password_hash

from backend.auth_decorators import (
    admin_required,
    api_key_required,
    can_delete_post,
    can_edit_post,
    can_manage_users,
    get_current_user,
    login_required,
    role_required,
)
from backend.models import create_post, create_user, get_db_context


@login_required
def _login_view():
    return {'ok': True}


@role_required('admin', 'editor')
def _editor_view():
    return {'ok': True}


@admin_required
def _admin_view():
    return {'ok': True}


@can_edit_post
def _edit_view(post_id):
    return {'post_id': post_id}


@can_delete_post
def _delete_view(post_id):
    return {'post_id': post_id}


@can_manage_users
def _manage_users_view():
    return {'ok': True}


@api_key_required
def _api_key_view():
    return {'ok': True}


def _register_redirect_targets(app):
    """注册装饰器里 url_for 会用到的目标端点。"""
    auth_bp = Blueprint('auth', __name__)

    @auth_bp.route('/login')
    def login():
        return 'login'

    @auth_bp.route('/logout')
    def logout():
        return 'logout'

    blog_bp = Blueprint('blog', __name__)

    @blog_bp.route('/')
    def index():
        return 'index'

    @blog_bp.route('/post/<int:post_id>')
    def view_post(post_id):
        return f'post {post_id}'

    admin_bp = Blueprint('admin', __name__)

    @admin_bp.route('/admin')
    def admin_dashboard():
        return 'admin'

    for blueprint in (auth_bp, blog_bp, admin_bp):
        app.register_blueprint(blueprint)


@pytest.fixture
def decorator_app(temp_db):
    app = Flask('auth-decorator-tests')
    app.secret_key = 'test-secret-key'
    _register_redirect_targets(app)
    for rule, endpoint, view, methods in [
        ('/_t/login', 't_login', _login_view, ['GET']),
        ('/_t/editor', 't_editor', _editor_view, ['GET']),
        ('/_t/admin', 't_admin', _admin_view, ['GET']),
        ('/_t/edit/<int:post_id>', 't_edit', _edit_view, ['GET']),
        ('/_t/delete/<int:post_id>', 't_delete', _delete_view, ['GET']),
        ('/_t/manage', 't_manage', _manage_users_view, ['GET']),
        ('/_t/api-key', 't_api_key', _api_key_view, ['GET']),
    ]:
        app.add_url_rule(rule, endpoint, view, methods=methods)
    return app


@pytest.fixture
def client(decorator_app):
    return decorator_app.test_client()


def _login_as(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user['id']
        sess['username'] = user['username']


def _make_editor():
    return {
        'id': create_user(
            username='test_editor',
            password_hash=generate_password_hash('EditorPass123!'),
            role='editor',
        ),
        'username': 'test_editor',
        'role': 'editor',
    }


class TestLoginRequired:

    def test_anonymous_html_request_redirects_to_login(self, client):
        response = client.get('/_t/login')

        assert response.status_code == 302
        assert '/login' in response.headers['Location']

    def test_anonymous_json_request_gets_401(self, client):
        response = client.get('/_t/login', headers={'Accept': 'application/json'})

        assert response.status_code == 401
        assert response.get_json()['success'] is False

    def test_anonymous_xhr_request_gets_401(self, client):
        response = client.get('/_t/login', headers={'X-Requested-With': 'XMLHttpRequest'})

        assert response.status_code == 401

    def test_logged_in_user_passes(self, client, test_admin_user):
        _login_as(client, test_admin_user)

        assert client.get('/_t/login').get_json() == {'ok': True}

    def test_inactive_user_is_logged_out(self, client, test_user):
        _login_as(client, test_user)
        with get_db_context() as conn:
            conn.execute('UPDATE users SET is_active = 0 WHERE id = ?', (test_user['id'],))

        response = client.get('/_t/login')

        assert response.status_code == 302
        with client.session_transaction() as sess:
            assert 'user_id' not in sess

    def test_deleted_user_is_logged_out(self, client, test_user):
        _login_as(client, test_user)
        with get_db_context() as conn:
            conn.execute('DELETE FROM users WHERE id = ?', (test_user['id'],))

        response = client.get('/_t/login')

        assert response.status_code == 302
        with client.session_transaction() as sess:
            assert 'user_id' not in sess

    def test_session_role_is_refreshed_from_database(self, client, test_admin_user):
        _login_as(client, test_admin_user)
        with client.session_transaction() as sess:
            sess['role'] = 'author'

        client.get('/_t/login')

        with client.session_transaction() as sess:
            assert sess['role'] == 'admin'


class TestRoleRequired:

    @pytest.mark.parametrize('path', ['/_t/editor', '/_t/admin', '/_t/manage'])
    def test_anonymous_is_redirected(self, client, path):
        response = client.get(path)

        assert response.status_code == 302
        assert '/login' in response.headers['Location']

    def test_author_is_denied_editor_area(self, client, test_user):
        _login_as(client, test_user)

        response = client.get('/_t/editor')

        assert response.status_code == 302
        assert response.headers['Location'].endswith('/')

    def test_editor_can_reach_editor_area(self, client, temp_db):
        _login_as(client, _make_editor())

        assert client.get('/_t/editor').get_json() == {'ok': True}

    def test_editor_cannot_reach_admin_area(self, client, temp_db):
        _login_as(client, _make_editor())

        assert client.get('/_t/admin').status_code == 302

    def test_admin_can_reach_admin_area(self, client, test_admin_user):
        _login_as(client, test_admin_user)

        assert client.get('/_t/admin').get_json() == {'ok': True}


class TestPostOwnership:

    def test_author_can_edit_own_post(self, client, test_user, temp_db):
        post_id = create_post('Mine', 'body', True, None, test_user['id'])
        _login_as(client, test_user)

        assert client.get(f'/_t/edit/{post_id}').get_json() == {'post_id': post_id}

    def test_author_cannot_edit_others_post(self, client, test_user, test_admin_user, temp_db):
        post_id = create_post('Theirs', 'body', True, None, test_admin_user['id'])
        _login_as(client, test_user)

        response = client.get(f'/_t/edit/{post_id}')

        assert response.status_code == 302
        assert f'/post/{post_id}' in response.headers['Location']

    def test_editor_can_edit_any_post(self, client, test_admin_user, temp_db):
        post_id = create_post('Any', 'body', True, None, test_admin_user['id'])
        _login_as(client, _make_editor())

        assert client.get(f'/_t/edit/{post_id}').status_code == 200

    def test_missing_post_redirects(self, client, test_admin_user):
        _login_as(client, test_admin_user)

        assert client.get('/_t/edit/999999').status_code == 302

    def test_author_cannot_delete_post(self, client, test_user, temp_db):
        post_id = create_post('Keep', 'body', True, None, test_user['id'])
        _login_as(client, test_user)

        response = client.get(f'/_t/delete/{post_id}')

        assert response.status_code == 302
        assert '/admin' in response.headers['Location']

    def test_admin_can_delete_post(self, client, test_admin_user, temp_db):
        post_id = create_post('Doomed', 'body', True, None, test_admin_user['id'])
        _login_as(client, test_admin_user)

        assert client.get(f'/_t/delete/{post_id}').status_code == 200


class TestManageUsers:

    def test_author_is_redirected(self, client, test_user):
        _login_as(client, test_user)

        response = client.get('/_t/manage')

        assert response.status_code == 302
        assert '/admin' in response.headers['Location']

    def test_admin_passes(self, client, test_admin_user):
        _login_as(client, test_admin_user)

        assert client.get('/_t/manage').get_json() == {'ok': True}


class TestApiKeyRequired:

    def test_valid_api_key_passes(self, client, test_admin_user, temp_db):
        from backend.models import generate_api_key
        api_key = generate_api_key(test_admin_user['id'])

        response = client.get('/_t/api-key', headers={'X-API-Key': api_key})

        assert response.status_code == 200
        assert response.get_json() == {'ok': True}

    @pytest.mark.parametrize('headers', [{}, {'X-API-Key': 'not-a-key'}])
    def test_missing_or_invalid_key_gets_401(self, client, headers):
        response = client.get('/_t/api-key', headers=headers)

        assert response.status_code == 401
        assert response.get_json()['success'] is False

    def test_explicit_api_key_takes_precedence_over_session(self, client, test_admin_user):
        from backend.models import generate_api_key

        _login_as(client, test_admin_user)
        # 显式携带无效 Key 时不回退 session，直接拒绝
        bad = client.get('/_t/api-key', headers={'X-API-Key': 'irrelevant'})
        assert bad.status_code == 401

        # 显式携带有效 Key 时按 Key 所属身份放行
        api_key = generate_api_key(test_admin_user['id'])
        ok = client.get('/_t/api-key', headers={'X-API-Key': api_key})
        assert ok.status_code == 200


class TestGetCurrentUser:

    def test_anonymous_returns_none(self, client):
        with client.application.test_request_context('/'):
            assert get_current_user() is None

    def test_logged_in_returns_user(self, client, test_admin_user):
        with client.application.test_request_context('/'):
            session['user_id'] = test_admin_user['id']
            session['username'] = test_admin_user['username']

            user = get_current_user()

        assert user['id'] == test_admin_user['id']
        assert user['role'] == 'admin'
