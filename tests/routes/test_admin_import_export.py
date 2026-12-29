"""后台导入导出路由的端到端测试（真实文件与真实导入逻辑）。"""

import io
import json
import zipfile

import pytest

import backend.services.transfer.export as export_module
from backend.models import create_post, get_category_by_name
from backend.routes.admin import import_export as import_export_routes


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


@pytest.fixture
def export_env(tmp_path, monkeypatch):
    """导出目录与上传目录都指向临时路径。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(export_module, 'BASE_DIR', tmp_path)
    monkeypatch.setattr(import_export_routes, 'BASE_DIR', tmp_path)
    images = tmp_path / 'static' / 'uploads' / 'images'
    images.mkdir(parents=True)
    (images / 'keep.jpg').write_bytes(b'jpeg-bytes')
    return tmp_path


def _json_posts(*titles):
    return json.dumps({'posts': [
        {'title': title, 'content': f'<p>{title} body</p>', 'is_published': True}
        for title in titles
    ]}).encode('utf-8')


def _markdown_zip(member='posts/hello.md', body='---\ntitle: Hello MD\npublished: true\n---\n\n正文'):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        zf.writestr(member, body)
    return buffer.getvalue()


class TestExportRoutes:

    def test_export_page_requires_admin(self, client, test_user):
        _login(client, test_user)

        assert client.get('/admin/export').status_code == 302

    def test_export_page_renders_for_admin(self, client, test_admin_user):
        _login(client, test_admin_user)

        assert client.get('/admin/export').status_code == 200

    def test_export_json_returns_attachment_with_posts(self, client, test_admin_user, export_env, temp_db):
        create_post('Exported Post', '<p>body</p>', True, None, test_admin_user['id'])
        _login(client, test_admin_user)

        response = client.get('/admin/export/json')

        assert response.status_code == 200
        assert response.mimetype == 'application/json'
        assert '.json' in response.headers['Content-Disposition']
        data = json.loads(response.get_data(as_text=True))
        assert [post['title'] for post in data['posts']] == ['Exported Post']

    def test_export_markdown_returns_zip_with_posts_and_images(self, client, test_admin_user, export_env, temp_db):
        (export_env / 'static' / 'uploads' / 'images' / 'orphan.jpg').write_bytes(b'orphan')
        create_post('Markdown Export', '<p>hello</p><img src="/static/uploads/images/keep.jpg">',
                    True, None, test_admin_user['id'])
        _login(client, test_admin_user)

        response = client.get('/admin/export/markdown')

        assert response.status_code == 200
        with zipfile.ZipFile(io.BytesIO(response.get_data())) as zf:
            names = zf.namelist()
        assert any(name.startswith('posts/') and name.endswith('.md') for name in names)
        assert any(name == 'images/keep.jpg' for name in names)
        # 只复制正文引用的图片，未被引用的孤儿图不进入导出包
        assert 'images/orphan.jpg' not in names
        assert 'README.md' in names

    def test_export_full_contains_json_and_images(self, client, test_admin_user, export_env, temp_db):
        create_post('Full Export', '<p>hello</p><img src="/static/uploads/images/keep.jpg">',
                    True, None, test_admin_user['id'])
        _login(client, test_admin_user)

        response = client.get('/admin/export/full')

        assert response.status_code == 200
        assert response.mimetype == 'application/zip'
        with zipfile.ZipFile(io.BytesIO(response.get_data())) as zf:
            names = zf.namelist()
            payload = json.loads(zf.read('blog_export.json'))
        assert 'images/keep.jpg' in names
        assert payload['total_posts'] == 1

    def test_export_knowledge_only_includes_knowledge_space(self, client, test_admin_user, export_env, temp_db):
        from backend.models import create_kb_category, create_knowledge_doc
        category_id = create_kb_category('Export KB Cat')
        create_knowledge_doc('KB Doc', 'content', category_id, author_id=test_admin_user['id'])
        create_post('Blog Doc', 'content', True, None, test_admin_user['id'])
        _login(client, test_admin_user)

        response = client.get('/admin/export/knowledge')

        with zipfile.ZipFile(io.BytesIO(response.get_data())) as zf:
            payload = json.loads(zf.read('blog_export.json'))
        assert payload['total_posts'] == 1
        assert payload['posts'][0]['title'] == 'KB Doc'

    def test_export_failure_redirects_with_flash(self, client, test_admin_user, export_env, monkeypatch):
        def _boom(*args, **kwargs):
            raise RuntimeError('disk full')

        monkeypatch.setattr(export_module, 'export_to_json', _boom)
        _login(client, test_admin_user)

        response = client.get('/admin/export/json', follow_redirects=True)

        assert response.status_code == 200
        assert '导出失败' in response.get_data(as_text=True)


class TestImportJson:

    def test_import_page_requires_editor_role(self, client, test_user):
        _login(client, test_user)

        assert client.get('/admin/import').status_code == 302

    def test_import_page_renders(self, client, test_admin_user):
        _login(client, test_admin_user)

        assert client.get('/admin/import').status_code == 200

    def test_missing_file_flashes_error(self, client, test_admin_user, export_env):
        _login(client, test_admin_user)

        response = client.post('/admin/import/json', data={}, follow_redirects=True)

        assert '没有上传文件' in response.get_data(as_text=True)

    def test_empty_filename_flashes_error(self, client, test_admin_user, export_env):
        _login(client, test_admin_user)

        response = client.post(
            '/admin/import/json',
            data={'import_file': (io.BytesIO(b'[]'), '')},
            content_type='multipart/form-data',
            follow_redirects=True,
        )

        assert '没有选择文件' in response.get_data(as_text=True)

    def test_unsupported_extension_is_rejected(self, client, test_admin_user, export_env):
        _login(client, test_admin_user)

        response = client.post(
            '/admin/import/json',
            data={'import_file': (io.BytesIO(b'data'), 'posts.txt')},
            content_type='multipart/form-data',
            follow_redirects=True,
        )

        assert '只支持 JSON' in response.get_data(as_text=True)

    def test_json_import_creates_posts_with_category_and_tags(
        self, client, test_admin_user, export_env, temp_db
    ):
        payload = json.dumps({'posts': [{
            'title': 'Imported JSON',
            'content': '<p>body</p>',
            'is_published': True,
            'category_name': 'Imported Cat',
            'tags': 'one,two',
        }]}).encode('utf-8')
        _login(client, test_admin_user)

        response = client.post(
            '/admin/import/json',
            data={'import_file': (io.BytesIO(payload), 'export.json')},
            content_type='multipart/form-data',
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert '导入成功' in response.get_data(as_text=True)
        with client.application.app_context():
            from backend.models import get_db_context
            with get_db_context() as conn:
                row = conn.execute(
                    "SELECT id FROM posts WHERE title = 'Imported JSON'"
                ).fetchone()
        assert row is not None
        assert get_category_by_name('Imported Cat') is not None

    def test_dry_run_does_not_persist(self, client, test_admin_user, export_env, temp_db):
        _login(client, test_admin_user)

        response = client.post(
            '/admin/import/json',
            data={
                'import_file': (io.BytesIO(_json_posts('Dry Run Post')), 'export.json'),
                'dry_run': '1',
            },
            content_type='multipart/form-data',
            follow_redirects=True,
        )

        assert '预检' in response.get_data(as_text=True)
        with client.application.app_context():
            from backend.models import get_db_context
            with get_db_context() as conn:
                row = conn.execute(
                    "SELECT id FROM posts WHERE title = 'Dry Run Post'"
                ).fetchone()
        assert row is None

    def test_zip_import_restores_images(self, client, test_admin_user, export_env, temp_db):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as zf:
            zf.writestr('blog_export.json', _json_posts('Zip Post'))
            zf.writestr('images/restored.png', b'png-bytes')
        _login(client, test_admin_user)

        response = client.post(
            '/admin/import/json',
            data={'import_file': (io.BytesIO(buffer.getvalue()), 'full.zip')},
            content_type='multipart/form-data',
            follow_redirects=True,
        )

        assert '已恢复 1 个' in response.get_data(as_text=True)
        assert (export_env / 'static/uploads/images/restored.png').exists()

    def test_zip_without_json_is_rejected(self, client, test_admin_user, export_env):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as zf:
            zf.writestr('readme.txt', 'nothing here')
        _login(client, test_admin_user)

        response = client.post(
            '/admin/import/json',
            data={'import_file': (io.BytesIO(buffer.getvalue()), 'empty.zip')},
            content_type='multipart/form-data',
            follow_redirects=True,
        )

        assert '压缩包中没有找到 JSON' in response.get_data(as_text=True)

    def test_traversal_zip_is_rejected(self, client, test_admin_user, export_env):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as zf:
            zf.writestr('../evil.json', _json_posts('Evil'))
        _login(client, test_admin_user)

        response = client.post(
            '/admin/import/json',
            data={'import_file': (io.BytesIO(buffer.getvalue()), 'evil.zip')},
            content_type='multipart/form-data',
            follow_redirects=True,
        )

        assert '导入失败' in response.get_data(as_text=True)
        assert not (export_env.parent / 'evil.json').exists()


class TestImportMarkdown:

    def test_import_page_is_shared(self, client, test_admin_user):
        _login(client, test_admin_user)

        assert client.get('/admin/import').status_code == 200

    def test_markdown_zip_imports_post(self, client, test_admin_user, export_env, temp_db):
        _login(client, test_admin_user)

        response = client.post(
            '/admin/import/markdown',
            data={'import_file': (io.BytesIO(_markdown_zip()), 'posts.zip')},
            content_type='multipart/form-data',
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert '导入成功' in response.get_data(as_text=True)
        with client.application.app_context():
            from backend.models import get_db_context
            with get_db_context() as conn:
                row = conn.execute(
                    "SELECT id FROM posts WHERE title = 'Hello MD'"
                ).fetchone()
        assert row is not None

    def test_markdown_import_requires_zip(self, client, test_admin_user, export_env):
        _login(client, test_admin_user)

        response = client.post(
            '/admin/import/markdown',
            data={'import_file': (io.BytesIO(b'# hi'), 'note.md')},
            content_type='multipart/form-data',
            follow_redirects=True,
        )

        assert '只支持ZIP压缩包格式' in response.get_data(as_text=True)

    def test_markdown_zip_without_markdown_reports_error(self, client, test_admin_user, export_env):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as zf:
            zf.writestr('empty.txt', 'nothing')
        _login(client, test_admin_user)

        response = client.post(
            '/admin/import/markdown',
            data={'import_file': (io.BytesIO(buffer.getvalue()), 'posts.zip')},
            content_type='multipart/form-data',
            follow_redirects=True,
        )

        assert '未找到Markdown文件' in response.get_data(as_text=True)
