"""后台媒体库与图片上传接口测试。"""

import io

import pytest
from PIL import Image

from backend.routes.admin import media as media_routes
from backend.utils import image_upload


def _png_bytes(size=(32, 32), color=(20, 40, 200)):
    buffer = io.BytesIO()
    Image.new('RGB', size, color).save(buffer, format='PNG')
    return buffer.getvalue()


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


@pytest.fixture
def media_env(tmp_path, monkeypatch):
    """把媒体目录重定向到临时目录，避免污染真实 uploads。"""
    uploads = tmp_path / 'uploads'
    (uploads / 'images').mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(media_routes, 'UPLOAD_FOLDER', uploads)
    monkeypatch.setattr(image_upload, 'UPLOAD_FOLDER', uploads)
    # 上传接口会触发后台优化线程；测试里改为空操作，避免写入真实目录
    from backend.tasks import image_optimization_task
    monkeypatch.setattr(image_optimization_task, 'queue_image_optimization', lambda path: None)
    return uploads / 'images'


class TestMediaLibrary:
    """媒体库列表、搜索与删除保护。"""

    def test_lists_only_supported_images(self, client, test_admin_user, media_env):
        (media_env / 'a.jpg').write_bytes(b'jpeg')
        (media_env / 'b.webp').write_bytes(b'webp')
        (media_env / 'notes.txt').write_text('not an image')
        _login(client, test_admin_user)

        body = client.get('/admin/media/library').get_json()

        names = {item['name'] for item in body['items']}
        assert names == {'a.jpg', 'b.webp'}
        assert all(item['references'] == 0 for item in body['items'])

    def test_search_filters_by_filename(self, client, test_admin_user, media_env):
        (media_env / 'holiday-2026.jpg').write_bytes(b'jpeg')
        (media_env / 'work.png').write_bytes(b'png')
        _login(client, test_admin_user)

        body = client.get('/admin/media/library?q=holiday').get_json()

        assert [item['name'] for item in body['items']] == ['holiday-2026.jpg']

    def test_reference_count_matches_post_content(self, client, test_admin_user, media_env, temp_db):
        from backend.models import create_post
        (media_env / 'used.jpg').write_bytes(b'jpeg')
        create_post(
            'Uses image',
            '<p><img src="/static/uploads/images/used.jpg"></p>',
            True,
            None,
            test_admin_user['id'],
        )
        _login(client, test_admin_user)

        body = client.get('/admin/media/library').get_json()

        assert body['items'][0]['references'] == 1

    def test_delete_unreferenced_image(self, client, test_admin_user, media_env):
        target = media_env / 'unused.jpg'
        target.write_bytes(b'jpeg')
        _login(client, test_admin_user)

        response = client.post('/admin/media/library/delete', json={'name': 'unused.jpg'})

        assert response.get_json()['success'] is True
        assert not target.exists()

    def test_delete_referenced_image_is_blocked(self, client, test_admin_user, media_env, temp_db):
        from backend.models import create_post
        target = media_env / 'in-use.jpg'
        target.write_bytes(b'jpeg')
        create_post(
            'References image',
            '<p><img src="/static/uploads/images/in-use.jpg"></p>',
            True,
            None,
            test_admin_user['id'],
        )
        _login(client, test_admin_user)

        response = client.post('/admin/media/library/delete', json={'name': 'in-use.jpg'})

        assert response.status_code == 400
        assert response.get_json()['success'] is False
        assert target.exists()

    def test_delete_missing_image_returns_404(self, client, test_admin_user, media_env):
        _login(client, test_admin_user)

        response = client.post('/admin/media/library/delete', json={'name': 'nope.jpg'})

        assert response.status_code == 404

    def test_delete_does_not_escape_images_dir(self, client, test_admin_user, media_env):
        sibling = media_env.parent / 'secret.jpg'
        sibling.write_bytes(b'secret')
        _login(client, test_admin_user)

        response = client.post('/admin/media/library/delete', json={'name': '../secret.jpg'})

        assert response.status_code == 404
        assert sibling.exists()

    def test_author_cannot_delete(self, client, test_user, media_env):
        target = media_env / 'protected.jpg'
        target.write_bytes(b'jpeg')
        _login(client, test_user)

        response = client.post('/admin/media/library/delete', json={'name': 'protected.jpg'})

        assert response.status_code == 302
        assert target.exists()


class TestAdminUpload:
    """后台上传接口的校验与落盘。"""

    def test_upload_requires_login(self, client, media_env):
        response = client.post(
            '/admin/upload',
            data={'file': (io.BytesIO(_png_bytes()), 'x.png')},
            content_type='multipart/form-data',
        )

        assert response.status_code == 302

    def test_upload_without_file_returns_400(self, client, test_admin_user, media_env):
        _login(client, test_admin_user)

        response = client.post('/admin/upload', data={}, content_type='multipart/form-data')

        assert response.status_code == 400
        assert response.get_json()['success'] is False

    def test_upload_rejects_disallowed_extension(self, client, test_admin_user, media_env):
        _login(client, test_admin_user)

        response = client.post(
            '/admin/upload',
            data={'file': (io.BytesIO(b'<svg/>'), 'evil.svg')},
            content_type='multipart/form-data',
        )

        assert response.status_code == 400
        assert '不支持' in response.get_json()['error']

    def test_upload_rejects_corrupted_image(self, client, test_admin_user, media_env):
        _login(client, test_admin_user)

        response = client.post(
            '/admin/upload',
            data={'file': (io.BytesIO(b'not-an-image'), 'broken.png')},
            content_type='multipart/form-data',
        )

        assert response.status_code == 400
        assert response.get_json()['success'] is False

    def test_upload_rejects_oversized_payload(self, client, test_admin_user, media_env, monkeypatch):
        monkeypatch.setattr(image_upload, 'MAX_IMAGE_BYTES', 10)
        _login(client, test_admin_user)

        response = client.post(
            '/admin/upload',
            data={'file': (io.BytesIO(_png_bytes()), 'big.png')},
            content_type='multipart/form-data',
        )

        assert response.status_code == 400
        assert '大小超过限制' in response.get_json()['error']

    def test_upload_saves_file_and_creates_optimization_record(
        self, client, test_admin_user, media_env, temp_db
    ):
        from backend.models import get_db_context
        _login(client, test_admin_user)

        response = client.post(
            '/admin/upload',
            data={'file': (io.BytesIO(_png_bytes()), 'ok.png')},
            content_type='multipart/form-data',
        )

        body = response.get_json()
        assert response.status_code == 200
        assert body['success'] is True
        assert (media_env / body['filename']).exists()
        with get_db_context() as conn:
            row = conn.execute(
                'SELECT status FROM optimized_images WHERE original_path LIKE ?',
                (f'%{body["filename"]}',),
            ).fetchone()
        assert row is not None
        assert row['status'] == 'pending'


class TestMobileUpload:
    """移动端上传：API Key 与登录态两种认证。"""

    def test_api_key_upload_succeeds(self, client, test_admin_user, media_env, temp_db):
        from backend.models import generate_api_key
        api_key = generate_api_key(test_admin_user['id'])

        response = client.post(
            '/mobile/upload',
            data={'file': (io.BytesIO(_png_bytes()), 'mobile.png')},
            content_type='multipart/form-data',
            headers={'X-API-Key': api_key},
        )

        body = response.get_json()
        assert response.status_code == 200
        assert body['success'] is True
        assert (media_env / body['filename']).exists()

    def test_invalid_api_key_is_rejected(self, client, media_env):
        response = client.post(
            '/mobile/upload',
            data={'file': (io.BytesIO(_png_bytes()), 'mobile.png')},
            content_type='multipart/form-data',
            headers={'X-API-Key': 'wrong-key'},
        )

        assert response.status_code == 401

    def test_session_upload_succeeds(self, client, test_admin_user, media_env):
        _login(client, test_admin_user)

        response = client.post(
            '/mobile/upload',
            data={'file': (io.BytesIO(_png_bytes()), 'mobile.png')},
            content_type='multipart/form-data',
        )

        assert response.status_code == 200
        assert response.get_json()['success'] is True

    def test_missing_file_returns_helpful_message(self, client, test_admin_user, media_env):
        _login(client, test_admin_user)

        response = client.post('/mobile/upload', data={}, content_type='multipart/form-data')

        assert response.status_code == 400
        assert response.get_json()['message'] == '请选择要上传的图片文件'
