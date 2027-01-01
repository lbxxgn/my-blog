"""公开 API 的零散接口：分享二维码、原图反查、搜索 limit 兜底。"""

import base64
import uuid

import pytest

from backend.models import get_db_context

pytestmark = pytest.mark.integration


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


class TestShareQrcode:

    def test_returns_png_data_uri(self, client):
        response = client.get('/api/share/qrcode')

        assert response.status_code == 200
        qrcode_value = response.get_json()['qrcode']
        assert qrcode_value.startswith('data:image/png;base64,')
        payload = base64.b64decode(qrcode_value.split(',', 1)[1])
        assert payload.startswith(b'\x89PNG')

    def test_uses_supplied_url(self, client, monkeypatch):
        import qrcode as real_qrcode_module

        captured = {}

        class FakeQRCode:
            def __init__(self, *args, **kwargs):
                pass

            def add_data(self, url):
                captured['url'] = url

            def make(self, fit=True):
                pass

            def make_image(self, **kwargs):
                class FakeImage:
                    def save(self, buffer):
                        buffer.write(b'PNG')
                return FakeImage()

        monkeypatch.setattr(real_qrcode_module, 'QRCode', FakeQRCode)

        response = client.get('/api/share/qrcode?url=https://example.com/post/1')

        assert response.status_code == 200
        assert captured['url'] == 'https://example.com/post/1'


def _insert_optimized(**fields):
    columns = ', '.join(fields)
    placeholders = ', '.join('?' for _ in fields)
    with get_db_context() as conn:
        conn.execute(
            f'INSERT INTO optimized_images ({columns}) VALUES ({placeholders})',
            tuple(fields.values()),
        )


class TestOriginalImageUrl:

    def _unique_hash(self):
        return f'hash{uuid.uuid4().hex[:12]}'

    def test_missing_hash_returns_400(self, client):
        response = client.get('/api/image/original-url')

        assert response.status_code == 400
        assert response.get_json()['error'] == '缺少hash参数'

    @pytest.mark.parametrize('bad_hash', ['ab', 'has%20space', '../etc/passwd', 'a' * 80, '%25', 'abc_def%'])
    def test_invalid_hash_format_returns_400(self, client, bad_hash):
        """hash 仅允许字母数字与 _-，防止 LIKE 通配符放大匹配或非法输入。"""
        response = client.get('/api/image/original-url', query_string={'hash': bad_hash})

        assert response.status_code == 400
        assert response.get_json()['error'] == '无效的hash参数'

    @pytest.mark.parametrize('stored, expected', [
        ('static/uploads/images/a.jpg', '/static/uploads/images/a.jpg'),
        ('uploads/images/a.jpg', '/static/uploads/images/a.jpg'),
        ('/static/uploads/images/a.jpg', '/static/uploads/images/a.jpg'),
        ('/srv/app/uploads/images/a.jpg', '/static/uploads/images/a.jpg'),
    ])
    def test_exact_hash_match_maps_to_url(self, client, temp_db, stored, expected):
        hash_value = self._unique_hash()
        _insert_optimized(original_path=stored, original_hash=hash_value)

        body = client.get(f'/api/image/original-url?hash={hash_value}').get_json()

        assert body['success'] is True
        assert body['exists'] is True
        assert body['original_url'] == expected
        assert body['filename'] == 'a.jpg'

    def test_falls_back_to_optimized_file_path(self, client, temp_db):
        hash_value = self._unique_hash()
        _insert_optimized(
            original_path='static/uploads/images/fallback.jpg',
            original_hash='another-hash',
            thumbnail_path=f'static/uploads/optimized/{hash_value}_thumbnail.webp',
        )

        body = client.get(f'/api/image/original-url?hash={hash_value}').get_json()

        assert body['exists'] is True
        assert body['filename'] == 'fallback.jpg'

    def test_unknown_hash_reports_not_found(self, client, temp_db):
        hash_value = self._unique_hash()

        body = client.get(f'/api/image/original-url?hash={hash_value}').get_json()

        assert body == {
            'success': True,
            'original_url': None,
            'exists': False,
            'error': '未找到对应的原图文件',
        }

    def test_cached_result_short_circuits_database(self, client, temp_db, monkeypatch):
        hash_value = self._unique_hash()
        client.application.cache.set(
            f'original_image_url_{hash_value}',
            {'success': True, 'original_url': '/cached.png', 'exists': True},
            timeout=300,
        )

        def _boom(*args, **kwargs):
            raise AssertionError('database should not be queried on cache hit')

        monkeypatch.setattr('backend.models.get_db_context', _boom)

        body = client.get(f'/api/image/original-url?hash={hash_value}').get_json()

        assert body['original_url'] == '/cached.png'

    def test_database_error_returns_500(self, client, temp_db, monkeypatch):
        hash_value = self._unique_hash()

        def _boom(*args, **kwargs):
            raise RuntimeError('db gone')

        monkeypatch.setattr('backend.models.get_db_context', _boom)

        response = client.get(f'/api/image/original-url?hash={hash_value}')

        assert response.status_code == 500


class TestSearchLimitFallback:

    @pytest.mark.parametrize('limit', ['0', '-1', '9999', 'not-a-number'])
    def test_invalid_limits_fall_back_to_default(self, client, test_admin_user, limit):
        _login(client, test_admin_user)

        response = client.get(f'/api/search/all?q=flask&limit={limit}')

        assert response.status_code == 200
        body = response.get_json()
        assert 'posts' in body and 'docs' in body


def test_qrcode_rejects_too_long_url(client):
    response = client.get('/api/share/qrcode?url=' + 'a' * 1025)
    assert response.status_code == 400
