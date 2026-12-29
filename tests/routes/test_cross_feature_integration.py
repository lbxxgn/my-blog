"""P1 本批功能回归：桥接、统一搜索、站点设置、导入导出、移动后台、AI 状态。"""

import json
import zipfile

import pytest

from tests.routes.test_admin_lifecycle_features import _login


@pytest.mark.usefixtures('client')
class TestAiStatusAndCostRemoval:
    def test_ai_status_reports_configured(self, client, temp_db, test_user):
        from backend.models import update_user_ai_config
        _login(client, test_user)
        data = client.get('/admin/ai/status').get_json()
        assert data['ai_configured'] is False

        update_user_ai_config(test_user['id'], {'ai_api_key': 'sk-test-1234', 'ai_tag_generation_enabled': True})
        data = client.get('/admin/ai/status').get_json()
        assert data['ai_configured'] is True
        assert data['ai_enabled'] is True

    def test_ai_cost_is_not_displayed(self, client, temp_db, test_admin_user):
        _login(client, test_admin_user)
        page = client.get('/admin/ai/history').get_data(as_text=True)
        assert '总成本' not in page
        settings = client.get('/admin/ai/configure').get_data(as_text=True)
        assert '成本说明' not in settings


@pytest.mark.usefixtures('client')
class TestSiteAndEditEntry:
    def test_site_identity_can_be_updated(self, client, temp_db, test_admin_user):
        _login(client, test_admin_user)
        response = client.post('/admin/site/general', data={
            'site_name': '新站名',
            'site_description': '新的描述',
            'site_author': '新作者',
        })
        assert response.status_code == 302
        page = client.get('/').get_data(as_text=True)
        assert '新站名' in page
        manifest = client.get('/site.webmanifest').get_json()
        assert manifest['name'] == '新站名'

    def test_companion_display_name_updates_site_pages_and_resets(self, client, temp_db, test_admin_user):
        from backend.models import get_companion_display_name, update_companion_settings

        assert get_companion_display_name() == '伴侣'
        update_companion_settings(test_admin_user['id'], enabled=True)
        _login(client, test_admin_user)

        settings_page = client.get('/admin/site').get_data(as_text=True)
        assert 'name="companion_display_name"' in settings_page
        assert 'value="伴侣"' in settings_page

        form_data = {
            'site_name': '我的站点',
            'site_description': '',
            'site_author': '',
            'companion_display_name': '  阿迟  ',
        }
        response = client.post('/admin/site/general', data=form_data)
        assert response.status_code == 302
        assert get_companion_display_name() == '阿迟'

        home = client.get('/').get_data(as_text=True)
        studio = client.get('/companion').get_data(as_text=True)
        admin = client.get('/admin/companion').get_data(as_text=True)
        settings_page = client.get('/admin/site').get_data(as_text=True)
        assert '<h3 class="widget-title">阿迟</h3>' in home
        assert 'data-companion-name="阿迟"' in home
        assert '<strong>阿迟</strong>' in studio
        assert '>阿迟设置</' in studio
        assert '{{ companion_name }}' not in studio
        assert '<h2>阿迟设置</h2>' in admin
        assert 'value="阿迟"' in settings_page

        form_data['companion_display_name'] = '名' * 25
        client.post('/admin/site/general', data=form_data)
        assert get_companion_display_name() == '阿迟'

        form_data['companion_display_name'] = ''
        client.post('/admin/site/general', data=form_data)
        assert get_companion_display_name() == '伴侣'
        assert '<h3 class="widget-title">伴侣</h3>' in client.get('/').get_data(as_text=True)

    def test_post_page_shows_edit_link_for_author(self, client, temp_db, test_user):
        from backend.models import create_post
        post_id = create_post('Editable', 'body', True, None, test_user['id'])
        _login(client, test_user)
        page = client.get(f'/post/{post_id}').get_data(as_text=True)
        assert f'/admin/edit/{post_id}' in page

        client.get('/logout')
        page = client.get(f'/post/{post_id}').get_data(as_text=True)
        assert f'/admin/edit/{post_id}' not in page


@pytest.mark.usefixtures('client')
class TestBlogKnowledgeBridge:
    def test_precipitate_is_idempotent_and_backlinked(self, client, temp_db, test_user):
        from backend.models import create_post, create_kb_category, get_db_connection
        cat_id = create_kb_category('Bridge KB', space='knowledge')
        post_id = create_post('Bridge post', '<p>hello</p>', True, None, test_user['id'])
        _login(client, test_user)

        first = client.post(f'/post/{post_id}/precipitate', json={'category_id': cat_id}).get_json()
        second = client.post(f'/post/{post_id}/precipitate', json={'category_id': cat_id}).get_json()
        assert first['success'] and second['success']
        assert first['doc_id'] == second['doc_id']

        conn = get_db_connection()
        count = conn.execute("SELECT COUNT(*) AS c FROM posts WHERE source_post_id = ? AND post_type = 'knowledge'", (post_id,)).fetchone()['c']
        conn.close()
        assert count == 1

        page = client.get(f'/post/{post_id}').get_data(as_text=True)
        assert '已沉淀到知识库' in page

    def test_doc_can_be_converted_to_blog_draft_once(self, client, temp_db, test_user):
        from backend.models import create_kb_category, create_knowledge_doc, get_db_connection
        cat_id = create_kb_category('Bridge KB 2', space='knowledge')
        doc_id = create_knowledge_doc('Doc to blog', 'markdown body', cat_id, author_id=test_user['id'])
        _login(client, test_user)

        first = client.post(f'/knowledge/doc/{doc_id}/to-blog')
        second = client.post(f'/knowledge/doc/{doc_id}/to-blog')
        assert first.status_code == 302 and second.status_code == 302

        conn = get_db_connection()
        rows = conn.execute("SELECT id, is_published FROM posts WHERE source_post_id = ? AND post_type = 'blog'", (doc_id,)).fetchall()
        conn.close()
        assert len(rows) == 1
        assert rows[0]['is_published'] == 0


@pytest.mark.usefixtures('client')
class TestUnifiedSearch:
    def test_all_source_includes_docs_cards_annotations(self, client, temp_db, test_user):
        from backend.models import create_post, create_kb_category, create_knowledge_doc, create_card, create_annotation
        create_post('flask blog', 'flask body', True, None, test_user['id'])
        cat_id = create_kb_category('Search KB', space='knowledge')
        create_knowledge_doc('flask doc', 'flask doc body', cat_id, author_id=test_user['id'])
        create_card(test_user['id'], 'flask card', 'card body', source='web')
        create_annotation(test_user['id'], 'https://example.com', 'flask annotation', '/p', 'yellow', 'note')

        _login(client, test_user)
        page = client.get('/search?q=flask&source=all').get_data(as_text=True)
        assert '/post/' in page
        assert '知识库' in page
        assert '卡片' in page
        assert '标注' in page
        assert 'flask' in page


@pytest.mark.usefixtures('client')
class TestExportImport:
    def test_json_export_contains_full_fields(self, temp_db, test_user, tmp_path):
        import backend.services.transfer.export as export
        from backend.models import create_post
        create_post('Full fields', 'body', True, None, test_user['id'], access_level='private',
                    post_type='knowledge', content_format='markdown')
        count, path = export.export_to_json(str(tmp_path))
        assert count >= 1
        data = json.loads(open(path, encoding='utf-8').read())
        item = data['posts'][0]
        for key in ('post_type', 'content_format', 'access_level', 'category_space'):
            assert key in item

    def test_dry_run_import_does_not_write(self, temp_db, test_user, tmp_path):
        from backend.models import create_post, get_db_connection
        from backend.services.transfer.import_posts import import_from_json
        create_post('Existing post', 'body', True, None, test_user['id'])
        payload = {'posts': [{
            'title': 'Preview only', 'content': 'body', 'is_published': 1,
            'created_at': '2024-01-01 00:00:00', 'content_format': 'html',
            'post_type': 'blog', 'access_level': 'public',
        }]}
        path = tmp_path / 'import.json'
        path.write_text(json.dumps(payload), encoding='utf-8')
        imported, skipped, messages = import_from_json(str(path), test_user['id'], dry_run=True)
        assert imported == 1
        conn = get_db_connection()
        count = conn.execute("SELECT COUNT(*) AS c FROM posts WHERE title = 'Preview only'").fetchone()['c']
        conn.close()
        assert count == 0

    def test_full_export_zip_contains_json_and_images(self, temp_db, test_user, tmp_path, monkeypatch):
        import backend.services.transfer.export as export
        from backend.models import create_post
        uploads = tmp_path / 'static' / 'uploads' / 'images'
        uploads.mkdir(parents=True)
        (uploads / 'demo.jpg').write_bytes(b'jpg')
        monkeypatch.setattr(export, 'BASE_DIR', tmp_path)
        create_post('Export post', '<p>body</p><img src="/static/uploads/images/demo.jpg">',
                    True, None, test_user['id'])
        count, archive = export.export_full_archive(str(tmp_path / 'out'))
        assert count >= 1
        with zipfile.ZipFile(archive) as zf:
            names = set(zf.namelist())
        assert 'blog_export.json' in names
        assert 'images/demo.jpg' in names

    def test_safe_extract_rejects_path_traversal(self, tmp_path):
        from backend.routes.admin.import_export import _safe_extract_zip
        archive = tmp_path / 'evil.zip'
        with zipfile.ZipFile(archive, 'w') as zf:
            zf.writestr('../evil.txt', 'bad')
        with pytest.raises(ValueError):
            _safe_extract_zip(archive, tmp_path / 'out')


@pytest.mark.usefixtures('client')
class TestKnowledgeTreeCompletion:
    def test_category_delete_requires_target_when_docs_exist(self, client, temp_db, test_admin_user):
        from backend.models import create_kb_category, create_knowledge_doc, get_category_by_id, get_knowledge_doc
        source = create_kb_category('Move source', space='knowledge')
        target = create_kb_category('Move target', space='knowledge')
        doc_id = create_knowledge_doc('Movable doc', 'body', source, author_id=test_admin_user['id'])
        _login(client, test_admin_user)

        response = client.post(f'/knowledge/category/{source}/delete')
        assert response.status_code == 302
        assert get_category_by_id(source) is not None

        response = client.post(f'/knowledge/category/{source}/delete', data={'target_category_id': target})
        assert response.status_code == 302
        assert get_category_by_id(source) is None
        assert get_knowledge_doc(doc_id)['category_id'] == target

    def test_tree_renders_document_drag_handle(self, client, temp_db, test_admin_user):
        from backend.models import create_kb_category, create_knowledge_doc
        cat_id = create_kb_category('Drag cat', space='knowledge')
        create_knowledge_doc('Drag doc', 'body', cat_id, author_id=test_admin_user['id'])
        _login(client, test_admin_user)
        page = client.get('/knowledge/').get_data(as_text=True)
        assert 'kb-doc-drag' in page


@pytest.mark.usefixtures('client')
class TestMobileAdminNav:
    def test_admin_pages_have_mobile_nav(self, client, temp_db, test_admin_user):
        _login(client, test_admin_user)
        page = client.get('/admin/comments').get_data(as_text=True)
        assert 'mobile-admin-nav' in page


@pytest.mark.usefixtures('client')
class TestLoginNoRateLimit:
    def test_repeated_failed_logins_are_not_rate_limited(self, client, temp_db, test_user):
        for _ in range(8):
            response = client.post('/login', data={'username': 'nobody', 'password': 'wrong'})
        assert response.status_code != 429
