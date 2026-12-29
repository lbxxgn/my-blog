"""文章详情页的权限分支、密码验证、沉淀与评论校验。"""

import pytest

from backend.models import create_kb_category, create_post
from backend.routes.blog import post_detail as detail

pytestmark = pytest.mark.integration


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _deny(reason):
    return lambda *args, **kwargs: {'allowed': False, 'reason': reason}


class TestViewPostAccess:

    def test_publish_due_posts_failure_is_swallowed(self, client, temp_db, monkeypatch):
        import backend.models as models

        post_id = create_post('Visible', '<p>ok</p>', True, None, None)
        monkeypatch.setattr(models, 'publish_due_posts',
                            lambda: (_ for _ in ()).throw(RuntimeError('scheduler')))

        assert client.get(f'/post/{post_id}').status_code == 200

    def test_password_protected_post_renders_prompt(self, client, temp_db, monkeypatch):
        post_id = create_post('Locked', '<p>secret</p>', True, None, None,
                              access_level='password', access_password='pw')
        monkeypatch.setattr(detail, 'check_post_access', _deny('password_required'))

        response = client.get(f'/post/{post_id}')

        assert response.status_code == 200
        assert '密码' in response.get_data(as_text=True)

    def test_login_required_redirects_to_login(self, client, temp_db, monkeypatch):
        post_id = create_post('Members', '<p>x</p>', True, None, None, access_level='login')
        monkeypatch.setattr(detail, 'check_post_access', _deny('login_required'))

        response = client.get(f'/post/{post_id}')

        assert response.status_code == 302
        assert '/login' in response.headers['Location']

    def test_private_post_redirects_home(self, client, temp_db, monkeypatch):
        post_id = create_post('Private', '<p>x</p>', True, None, None, access_level='private')
        monkeypatch.setattr(detail, 'check_post_access', _deny('private'))

        response = client.get(f'/post/{post_id}', follow_redirects=True)

        assert '私密文章' in response.get_data(as_text=True)

    def test_markdown_post_body_overrides_prewrap_spacing(self, client, temp_db):
        md_id = create_post('MD Spacing', '第一段\n\n第二段', True, None, None,
                            content_format='markdown')
        html_id = create_post('HTML Spacing', '<p>第一段</p><p>第二段</p>', True, None, None,
                              content_format='html')

        md_page = client.get(f'/post/{md_id}').get_data(as_text=True)
        html_page = client.get(f'/post/{html_id}').get_data(as_text=True)

        assert 'class="post-content markdown-content"' in md_page
        assert 'class="post-content markdown-content"' not in html_page

    def test_unknown_deny_reason_redirects_home(self, client, temp_db, monkeypatch):
        post_id = create_post('Denied', '<p>x</p>', True, None, None)
        monkeypatch.setattr(detail, 'check_post_access', _deny('banned'))

        response = client.get(f'/post/{post_id}', follow_redirects=True)

        assert '无权访问此文章' in response.get_data(as_text=True)

    def test_knowledge_post_requires_login(self, client, temp_db):
        post_id = create_post('KB Note', 'markdown', True, None, None,
                              post_type='knowledge', content_format='markdown')

        response = client.get(f'/post/{post_id}')

        assert response.status_code == 302
        assert '/login' in response.headers['Location']

    def test_missing_post_redirects_with_flash(self, client, temp_db):
        response = client.get('/post/99999', follow_redirects=True)

        assert '文章不存在' in response.get_data(as_text=True)


class TestVerifyPassword:

    def test_empty_password_is_rejected(self, client, temp_db):
        post_id = create_post('Locked', 'x', True, None, None,
                              access_level='password', access_password='pw')

        response = client.post(f'/post/{post_id}/verify-password', json={'password': ''})

        assert response.status_code == 400
        assert response.get_json()['message'] == '请输入密码'

    def test_wrong_password_is_rejected(self, client, temp_db, monkeypatch):
        post_id = create_post('Locked', 'x', True, None, None,
                              access_level='password', access_password='pw')
        monkeypatch.setattr(detail, 'verify_post_password', lambda *a: False)

        response = client.post(f'/post/{post_id}/verify-password', json={'password': 'bad'})

        assert response.status_code == 401
        assert '密码错误' in response.get_json()['message']

    def test_correct_password_unlocks_session(self, client, temp_db, monkeypatch):
        post_id = create_post('Locked', 'x', True, None, None,
                              access_level='password', access_password='pw')
        monkeypatch.setattr(detail, 'verify_post_password', lambda *a: True)

        with client.session_transaction() as sess:
            sess.pop('unlocked_posts', None)

        body = client.post(f'/post/{post_id}/verify-password',
                           json={'password': 'pw'}).get_json()

        assert body['success'] is True
        assert body['redirect'].endswith(f'/post/{post_id}')
        with client.session_transaction() as sess:
            assert sess['unlocked_posts'][str(post_id)] is True


class TestPrecipitate:

    def test_anonymous_is_rejected(self, client, temp_db):
        post_id = create_post('Public', 'x', True, None, None)

        response = client.post(f'/post/{post_id}/precipitate', json={'category_id': 1})

        assert response.status_code == 401

    def test_missing_post_returns_404(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/post/99999/precipitate', json={'category_id': 1})

        assert response.status_code == 404

    def test_unpublished_post_of_others_returns_403(self, client, test_admin_user, test_user, temp_db):
        post_id = create_post('Draft', 'x', False, None, test_admin_user['id'])
        _login(client, test_user)

        response = client.post(f'/post/{post_id}/precipitate', json={'category_id': 1})

        assert response.status_code == 403
        assert response.get_json()['error'] == '无权访问该文章'

    def test_access_denied_returns_403(self, client, test_user, temp_db, monkeypatch):
        post_id = create_post('Restricted', 'x', True, None, None, access_level='login')
        monkeypatch.setattr(detail, 'check_post_access', _deny('login_required'))
        _login(client, test_user)

        response = client.post(f'/post/{post_id}/precipitate', json={'category_id': 1})

        assert response.status_code == 403

    @pytest.mark.parametrize('category_id', [None, 'abc'])
    def test_non_numeric_category_is_rejected(self, client, test_user, temp_db, category_id):
        post_id = create_post('Public', 'x', True, None, None)
        _login(client, test_user)

        response = client.post(f'/post/{post_id}/precipitate',
                               json={'category_id': category_id})

        assert response.status_code == 400
        assert response.get_json()['error'] == '请选择目标目录'

    def test_blog_category_is_rejected(self, client, test_user, temp_db):
        from backend.models import create_category

        post_id = create_post('Public', 'x', True, None, None)
        category_id = create_category('Blog Target')
        _login(client, test_user)

        response = client.post(f'/post/{post_id}/precipitate',
                               json={'category_id': category_id})

        assert response.status_code == 400
        assert response.get_json()['error'] == '目标目录不存在'

    def test_failed_precipitation_returns_400(self, client, test_user, temp_db, monkeypatch):
        post_id = create_post('Public', 'x', True, None, None)
        category_id = create_kb_category('KB Target')
        monkeypatch.setattr(detail, 'precipitate_post_to_knowledge', lambda *a: None)
        _login(client, test_user)

        response = client.post(f'/post/{post_id}/precipitate',
                               json={'category_id': category_id})

        assert response.status_code == 400
        assert response.get_json()['error'] == '文章不存在或沉淀失败'

    def test_form_payload_is_accepted(self, client, test_user, temp_db):
        post_id = create_post('Public', 'x', True, None, None)
        category_id = create_kb_category('KB Form Target')
        _login(client, test_user)

        response = client.post(f'/post/{post_id}/precipitate',
                               data={'category_id': category_id})

        assert response.status_code == 200
        assert response.get_json()['success'] is True


class TestAddComment:

    def test_missing_post_redirects(self, client, temp_db):
        response = client.post('/post/99999/comment', data={
            'author_name': 'Ann', 'content': 'hi',
        }, follow_redirects=True)

        assert '文章不存在' in response.get_data(as_text=True)

    def test_unpublished_post_returns_404(self, client, temp_db):
        post_id = create_post('Draft', 'x', False, None, None)

        response = client.post(f'/post/{post_id}/comment', data={
            'author_name': 'Ann', 'content': 'hi',
        })

        assert response.status_code == 404

    def test_access_denied_xhr_returns_403(self, client, temp_db, monkeypatch):
        post_id = create_post('Locked', 'x', True, None, None, access_level='password',
                              access_password='pw')
        monkeypatch.setattr(detail, 'check_post_access', _deny('password_required'))

        response = client.post(f'/post/{post_id}/comment',
                               data={'author_name': 'Ann', 'content': 'hi'},
                               headers={'X-Requested-With': 'XMLHttpRequest'})

        assert response.status_code == 403
        assert response.get_json()['error'] == '无权评论此文章'

    def test_access_denied_form_redirects(self, client, temp_db, monkeypatch):
        post_id = create_post('Locked', 'x', True, None, None, access_level='password',
                              access_password='pw')
        monkeypatch.setattr(detail, 'check_post_access', _deny('password_required'))

        response = client.post(f'/post/{post_id}/comment',
                               data={'author_name': 'Ann', 'content': 'hi'},
                               follow_redirects=True)

        assert '无权评论此文章' in response.get_data(as_text=True)

    def test_missing_name_is_rejected(self, client, temp_db):
        post_id = create_post('Public', 'x', True, None, None)

        response = client.post(f'/post/{post_id}/comment', data={'content': 'hi'})

        assert response.status_code == 302

    def test_name_too_long_is_rejected(self, client, temp_db):
        post_id = create_post('Public', 'x', True, None, None)

        response = client.post(f'/post/{post_id}/comment', data={
            'author_name': 'a' * 51, 'content': 'hi',
        }, headers={'X-Requested-With': 'XMLHttpRequest'})

        assert response.status_code == 400
        assert response.get_json()['error'] == '姓名过长'

    def test_content_too_long_is_rejected(self, client, temp_db):
        post_id = create_post('Public', 'x', True, None, None)

        response = client.post(f'/post/{post_id}/comment', data={
            'author_name': 'Ann', 'content': 'x' * 1001,
        }, headers={'X-Requested-With': 'XMLHttpRequest'})

        assert response.status_code == 400
        assert response.get_json()['error'] == '评论内容过长'
