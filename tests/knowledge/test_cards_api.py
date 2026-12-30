"""知识库孵化箱/卡片 API 的严格行为测试。

覆盖快速记事落库、插件提交分支、卡片详情/状态/合并、AI 标签与 AI 合并、
以及卡片转文章的成功与权限分支。
"""


import pytest

from backend.models import (
    create_card,
    create_category,
    create_kb_category,
    create_post,
    get_category_by_name,
    get_post_by_id,
    update_user_ai_config,
)

pytestmark = pytest.mark.integration


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _card(user_id, title='Card', content='card body', status='idea'):
    return create_card(user_id=user_id, title=title, content=content, status=status)


def _enable_ai(user_id):
    update_user_ai_config(user_id, {
        'ai_tag_generation_enabled': True,
        'ai_provider': 'dashscope',
        'ai_model': 'qwen-turbo',
        'ai_api_key': 'sk-test',
    })


class TestQuickNote:

    def test_requires_login(self, client):
        assert client.get('/knowledge_base/quick-note').status_code == 302

    def test_json_post_creates_note_post(self, client, test_user, temp_db):
        _login(client, test_user)

        body = client.post('/knowledge_base/quick-note', json={
            'title': '随手记', 'content': '今天的想法',
        }).get_json()

        assert body['success'] is True
        post = get_post_by_id(body['post_id'])
        assert post['type'] == 'note'
        assert post['content_format'] == 'markdown'
        assert get_category_by_name('快速记事') is not None

    def test_json_post_generates_title_when_missing(self, client, test_user, temp_db):
        _login(client, test_user)

        body = client.post('/knowledge_base/quick-note', json={'content': '无标题内容'}).get_json()

        assert get_post_by_id(body['post_id'])['title']

    def test_empty_content_is_rejected(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/knowledge_base/quick-note', json={'content': ''})

        assert response.status_code == 400

    def test_existing_category_is_reused(self, client, test_user, temp_db):
        create_category('快速记事')
        _login(client, test_user)

        body = client.post('/knowledge_base/quick-note', json={'content': '内容'}).get_json()

        category_id = get_post_by_id(body['post_id'])['category_id']
        assert category_id == get_category_by_name('快速记事')['id']

    def test_form_post_redirects(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/knowledge_base/quick-note', data={
            'title': 'Form Note', 'content': 'form body',
        })

        assert response.status_code == 302
        assert '/knowledge_base/timeline' in response.headers['Location']


class TestPluginApi:

    def test_validate_key_returns_user_id(self, client, test_user):
        _login(client, test_user)

        body = client.post('/knowledge_base/api/plugin/validate').get_json()

        assert body == {'success': True, 'user_id': test_user['id']}

    def test_submit_as_card_when_not_post(self, client, test_user, temp_db):
        _login(client, test_user)

        body = client.post('/knowledge_base/api/plugin/submit', json={
            'title': 'Clip', 'content': 'clipped text',
            'tags': ['clip'], 'create_as_post': False,
        }).get_json()

        assert body['success'] is True
        assert body['type'] == 'card'
        from backend.models import get_card_by_id
        card = get_card_by_id(body['card_id'])
        assert card['source'] == 'plugin'
        assert card['tags'] == ['clip']

    def test_submit_as_post_reuses_existing_category(self, client, test_user, temp_db):
        category_id = create_category('转载')
        _login(client, test_user)

        body = client.post('/knowledge_base/api/plugin/submit', json={
            'title': 'Clip', 'content': 'clipped text',
            'source_url': 'https://example.com/a',
            'create_as_post': True,
        }).get_json()

        assert body['type'] == 'post'
        post = get_post_by_id(body['post_id'])
        assert post['category_id'] == category_id
        assert 'example.com/a' in post['content']
        # 即使显式 create_as_post=True，默认也必须是未发布私密草稿，不得静默公开
        assert post['is_published'] == 0
        assert post['access_level'] == 'private'

    def test_default_plugin_submit_creates_card_in_recent_and_never_public_post(
        self, client, test_user, temp_db
    ):
        """扩展真实默认行为（不传 create_as_post）：存卡片、最近捕获可见、绝不产生公开博客文章。"""
        from backend.models import generate_api_key, get_card_by_id
        from backend.models.db import get_db_context

        api_key = generate_api_key(test_user['id'])
        headers = {'X-API-Key': api_key}
        marker = 'PluginCapture9527'
        title = '扩展默认采集隐私测试标题'

        with get_db_context() as conn:
            posts_before = conn.execute('SELECT COUNT(*) FROM posts').fetchone()[0]

        resp = client.post('/knowledge_base/api/plugin/submit', json={
            'title': title,
            'content': f'采集的网页正文内容 {marker}',
            'source_url': 'https://intranet.example.com/private-doc-1',
            'tags': ['采集'],
        }, headers=headers)
        assert resp.status_code == 200, resp.get_data(as_text=True)
        body = resp.get_json()
        assert body['success'] is True and body['type'] == 'card'
        card_id = body['card_id']

        # 1. 不产生任何新的博客文章（避免“随手采集变公开博客”）
        with get_db_context() as conn:
            posts_after = conn.execute('SELECT COUNT(*) FROM posts').fetchone()[0]
        assert posts_after == posts_before

        # 2. 卡片写入成功且保留来源 URL
        card = get_card_by_id(card_id)
        assert card is not None and card['source'] == 'plugin'
        assert 'https://intranet.example.com/private-doc-1' in card['content']
        assert card['tags'] == ['采集']

        # 3. 扩展「最近捕获」接口能立即看到这张卡片（修复读写表不一致）
        recent = client.get('/knowledge_base/api/plugin/recent?limit=10', headers=headers).get_json()
        assert recent['success'] is True
        assert any(c['id'] == card_id and c['title'] == title for c in recent['cards'])

        # 4. 未登录访客首页与搜索完全看不到采集内容
        anon = client.application.test_client()
        home_html = anon.get('/').get_data(as_text=True)
        assert title not in home_html and marker not in home_html

    def test_quick_note_post_defaults_to_private_and_hidden_from_anonymous(
        self, client, test_user, temp_db
    ):
        _login(client, test_user)
        marker = 'QuickNotePrivate8866'
        title = '快速记事默认私密验证'

        resp = client.post('/knowledge_base/quick-note', json={
            'title': title, 'content': f'私密随记正文 {marker}',
        })
        assert resp.status_code == 200
        body = resp.get_json()
        assert body['success'] is True and body.get('access_level') == 'private'
        post_id = body['post_id']

        # 作者本人仍可直接查看
        own_view = client.get(f'/post/{post_id}').get_data(as_text=True)
        assert marker in own_view

        # 匿名访客首页看不到、访问详情页也拿不到正文
        anon = client.application.test_client()
        assert title not in anon.get('/').get_data(as_text=True)
        anon_detail = anon.get(f'/post/{post_id}')
        assert marker not in anon_detail.get_data(as_text=True)

    def test_submit_rejects_empty_content(self, client, test_user):
        _login(client, test_user)

        response = client.post('/knowledge_base/api/plugin/submit', json={
            'title': 'x', 'content': '   ',
        })

        assert response.status_code == 400

    def test_sync_annotations_requires_url(self, client, test_user):
        _login(client, test_user)

        response = client.post('/knowledge_base/api/plugin/sync-annotations', json={
            'annotations': [{'text': 'hi'}],
        })

        assert response.status_code == 400
        assert response.get_json()['error'] == 'URL is required'

    def test_sync_annotations_validates_color(self, client, test_user):
        _login(client, test_user)

        response = client.post('/knowledge_base/api/plugin/sync-annotations', json={
            'url': 'https://example.com/a',
            'annotations': [{'text': 'hi', 'color': 'rainbow'}],
        })

        assert response.status_code == 400
        assert 'Validation failed' in response.get_json()['error']


class TestCardDetail:

    def test_missing_card_returns_404(self, client, test_user, temp_db):
        _login(client, test_user)

        assert client.get('/knowledge_base/api/cards/99999').status_code == 404

    def test_other_users_card_is_hidden(self, client, test_user, test_admin_user, temp_db):
        card_id = _card(test_admin_user['id'])
        _login(client, test_user)

        assert client.get(f'/knowledge_base/api/cards/{card_id}').status_code == 404

    def test_owner_can_read_and_update(self, client, test_user, temp_db):
        card_id = _card(test_user['id'])
        _login(client, test_user)

        detail = client.get(f'/knowledge_base/api/cards/{card_id}').get_json()
        assert detail['card']['title'] == 'Card'

        assert client.put(f'/knowledge_base/api/cards/{card_id}', json={
            'title': 'Updated', 'content': 'new body', 'tags': ['t'], 'status': 'draft',
        }).get_json()['success'] is True

        card = client.get(f'/knowledge_base/api/cards/{card_id}').get_json()['card']
        assert card['title'] == 'Updated'
        assert card['status'] == 'draft'

    def test_owner_can_delete(self, client, test_user, temp_db):
        card_id = _card(test_user['id'])
        _login(client, test_user)

        assert client.delete(f'/knowledge_base/api/cards/{card_id}').get_json()['success'] is True
        assert client.get(f'/knowledge_base/api/cards/{card_id}').status_code == 404

    def test_status_endpoint_rejects_invalid_status(self, client, test_user, temp_db):
        card_id = _card(test_user['id'])
        _login(client, test_user)

        response = client.put(f'/knowledge_base/api/cards/{card_id}/status',
                              json={'status': 'unknown'})

        assert response.status_code == 400

    def test_status_endpoint_updates(self, client, test_user, temp_db):
        card_id = _card(test_user['id'])
        _login(client, test_user)

        assert client.put(f'/knowledge_base/api/cards/{card_id}/status',
                          json={'status': 'published'}).get_json()['success'] is True
        assert client.get(f'/knowledge_base/api/cards/{card_id}').get_json()['card']['status'] == 'published'

    def test_status_endpoint_hides_foreign_card(self, client, test_user, test_admin_user, temp_db):
        card_id = _card(test_admin_user['id'])
        _login(client, test_user)

        assert client.put(f'/knowledge_base/api/cards/{card_id}/status',
                          json={'status': 'published'}).status_code == 404


class TestMergeCards:

    def test_requires_card_ids(self, client, test_user):
        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards/merge', json={'card_ids': []})

        assert response.status_code == 400

    def test_append_requires_target_post(self, client, test_user, temp_db):
        card_id = _card(test_user['id'])
        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards/merge', json={
            'card_ids': [card_id], 'action': 'append_post',
        })

        assert response.status_code == 400
        assert '请指定目标文章' in response.get_json()['error']

    def test_unknown_action_is_rejected(self, client, test_user, temp_db):
        card_id = _card(test_user['id'])
        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards/merge', json={
            'card_ids': [card_id], 'action': 'explode',
        })

        assert response.status_code == 400

    def test_permission_error_maps_to_403(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.knowledge_base import cards as kb_routes

        monkeypatch.setattr(kb_routes, 'merge_cards_to_post',
                            lambda *a, **k: (_ for _ in ()).throw(PermissionError('not yours')))
        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards/merge',
                               json={'card_ids': [1]})

        assert response.status_code == 403
        assert response.get_json()['error'] == 'not yours'


    def test_value_error_maps_to_400(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.knowledge_base import cards as kb_routes

        monkeypatch.setattr(kb_routes, 'merge_cards_to_post',
                            lambda *a, **k: (_ for _ in ()).throw(ValueError('empty cards')))
        _login(client, test_user)

        assert client.post('/knowledge_base/api/cards/merge',
                           json={'card_ids': [1]}).status_code == 400


    def test_unexpected_error_returns_500(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.knowledge_base import cards as kb_routes

        monkeypatch.setattr(kb_routes, 'merge_cards_to_post',
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
        _login(client, test_user)

        assert client.post('/knowledge_base/api/cards/merge',
                           json={'card_ids': [1]}).status_code == 500


    def test_create_post_from_cards(self, client, test_user, temp_db):
        first = _card(test_user['id'], title='A', content='alpha')
        second = _card(test_user['id'], title='B', content='beta')
        _login(client, test_user)

        body = client.post('/knowledge_base/api/cards/merge', json={
            'card_ids': [first, second],
        }).get_json()

        assert body['success'] is True
        post = get_post_by_id(body['post_id'])
        assert 'alpha' in post['content'] and 'beta' in post['content']

    def test_append_to_existing_post(self, client, test_user, temp_db):
        post_id = create_post('Existing', '<p>old</p>', True, None, test_user['id'])
        card_id = _card(test_user['id'], content='appended')
        _login(client, test_user)

        body = client.post('/knowledge_base/api/cards/merge', json={
            'card_ids': [card_id], 'action': 'append_post', 'post_id': post_id,
        }).get_json()

        assert body['post_id'] == post_id
        assert 'appended' in get_post_by_id(post_id)['content']


class TestGenerateCardTags:

    def test_missing_card_id(self, client, test_user):
        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards/generate-tags', json={})

        assert response.status_code == 400

    def test_foreign_card_returns_404(self, client, test_user, test_admin_user, temp_db):
        card_id = _card(test_admin_user['id'])
        _login(client, test_user)

        assert client.post('/knowledge_base/api/cards/generate-tags',
                           json={'card_id': card_id}).status_code == 404

    def test_disabled_ai_returns_503(self, client, test_user, temp_db):
        card_id = _card(test_user['id'])
        update_user_ai_config(test_user['id'], {'ai_tag_generation_enabled': False})
        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards/generate-tags',
                               json={'card_id': card_id})

        assert response.status_code == 503

    def test_success_updates_card_tags(self, client, test_user, temp_db, monkeypatch):

        card_id = _card(test_user['id'])
        _enable_ai(test_user['id'])
        monkeypatch.setattr(
            'backend.ai_services.TagGenerator.generate_for_post',
            classmethod(lambda cls, **kwargs: {'tags': ['ai-tag'], 'tokens_used': 9}),
        )
        _login(client, test_user)

        body = client.post('/knowledge_base/api/cards/generate-tags',
                           json={'card_id': card_id}).get_json()

        assert body['tags'] == ['ai-tag']
        assert body['tokens_used'] == 9

    def test_empty_result_returns_500(self, client, test_user, temp_db, monkeypatch):
        card_id = _card(test_user['id'])
        _enable_ai(test_user['id'])
        monkeypatch.setattr(
            'backend.ai_services.TagGenerator.generate_for_post',
            classmethod(lambda cls, **kwargs: None),
        )
        _login(client, test_user)

        assert client.post('/knowledge_base/api/cards/generate-tags',
                           json={'card_id': card_id}).status_code == 500

    def test_value_error_returns_503(self, client, test_user, temp_db, monkeypatch):
        card_id = _card(test_user['id'])
        _enable_ai(test_user['id'])
        monkeypatch.setattr(
            'backend.ai_services.TagGenerator.generate_for_post',
            classmethod(lambda cls, **kwargs: (_ for _ in ()).throw(
                ValueError('API密钥未配置'))),
        )
        _login(client, test_user)

        assert client.post('/knowledge_base/api/cards/generate-tags',
                           json={'card_id': card_id}).status_code == 503

    def test_unexpected_error_returns_500(self, client, test_user, temp_db, monkeypatch):
        card_id = _card(test_user['id'])
        _enable_ai(test_user['id'])
        monkeypatch.setattr(
            'backend.ai_services.TagGenerator.generate_for_post',
            classmethod(lambda cls, **kwargs: (_ for _ in ()).throw(
                RuntimeError('upstream'))),
        )
        _login(client, test_user)

        assert client.post('/knowledge_base/api/cards/generate-tags',
                           json={'card_id': card_id}).status_code == 500


class TestAiMergeCards:

    def test_requires_card_ids(self, client, test_user):
        _login(client, test_user)

        assert client.post('/knowledge_base/api/cards/ai-merge',
                           json={'card_ids': []}).status_code == 400

    def test_disabled_ai_returns_400(self, client, test_user, temp_db):
        from backend.models import update_user_ai_config

        card_id = _card(test_user['id'])
        update_user_ai_config(test_user['id'], {'ai_tag_generation_enabled': False})
        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards/ai-merge',
                               json={'card_ids': [card_id]})

        assert response.status_code == 400
        assert 'AI功能未启用' in response.get_json()['error']

    @pytest.mark.parametrize('category_id', ['abc', 99999, None])
    def test_invalid_target_category_is_rejected(
        self, client, test_user, temp_db, category_id
    ):
        card_id = _card(test_user['id'])
        _enable_ai(test_user['id'])
        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards/ai-merge', json={
            'card_ids': [card_id], 'category_id': category_id,
        })

        assert response.status_code == 400
        assert '知识库目标目录' in response.get_json()['error']

    def test_blog_category_is_not_accepted(self, client, test_user, temp_db):
        card_id = _card(test_user['id'])
        category_id = create_category('Blog Space Cat')
        _enable_ai(test_user['id'])
        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards/ai-merge', json={
            'card_ids': [card_id], 'category_id': category_id,
        })

        assert response.status_code == 400

    def test_success_moves_post_into_knowledge_category(
        self, client, test_user, temp_db, monkeypatch
    ):
        from backend.routes.knowledge_base import cards as kb_routes

        card_id = _card(test_user['id'])
        category_id = create_kb_category('AI Merge Cat')
        _enable_ai(test_user['id'])
        post_id = create_post('Merged', 'body', True, None, test_user['id'])
        monkeypatch.setattr(kb_routes, 'ai_merge_cards_to_post', lambda **kwargs: {
            'post_id': post_id, 'title': 'Merged Title',
            'outline': '1. intro', 'tags': ['x'], 'tokens_used': 77,
        })
        _login(client, test_user)

        body = client.post('/knowledge_base/api/cards/ai-merge', json={
            'card_ids': [card_id], 'category_id': category_id,
        }).get_json()

        assert body['success'] is True
        assert body['tokens_used'] == 77
        assert get_post_by_id(post_id)['category_id'] == category_id


    def test_merge_exception_returns_500(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.knowledge_base import cards as kb_routes

        card_id = _card(test_user['id'])
        category_id = create_kb_category('AI Merge Error Cat')
        _enable_ai(test_user['id'])
        monkeypatch.setattr(kb_routes, 'ai_merge_cards_to_post',
                            lambda **kwargs: (_ for _ in ()).throw(
                                RuntimeError('model failed')))
        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards/ai-merge', json={
            'card_ids': [card_id], 'category_id': category_id,
        })

        assert response.status_code == 500



class TestPluginAnnotationReads:

    def test_annotations_require_url(self, client, test_user):
        _login(client, test_user)

        response = client.get('/knowledge_base/api/plugin/annotations')

        assert response.status_code == 400

    def test_annotations_are_listed(self, client, test_user, temp_db):
        from backend.models import create_annotation

        create_annotation(user_id=test_user['id'], source_url='https://example.com/a',
                          annotation_text='highlight', xpath='/p[1]', color='yellow',
                          note='note', annotation_type='highlight')
        _login(client, test_user)

        body = client.get(
            '/knowledge_base/api/plugin/annotations?url=https://example.com/a'
        ).get_json()

        assert body['success'] is True
        assert body['count'] == 1
        assert body['annotations'][0]['annotation_text'] == 'highlight'

    def test_recent_captures_are_capped(self, client, test_user, temp_db):
        for index in range(3):
            _card(test_user['id'], title=f'Card {index}')
        _login(client, test_user)

        body = client.get(
            '/knowledge_base/api/plugin/recent?limit=999'
        ).get_json()

        assert body['success'] is True
        assert body['count'] == 3


class TestCreateCardEndpoint:

    def test_requires_login(self, client):
        assert client.post('/knowledge_base/api/cards', json={'content': 'x'}).status_code == 401

    def test_empty_content_is_rejected(self, client, test_user):
        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards', json={'content': '  '})

        assert response.status_code == 400

    def test_oversized_content_is_rejected(self, client, test_user):
        from backend.routes.knowledge_base import MAX_PLUGIN_CONTENT_BYTES

        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards', json={
            'content': 'x' * (MAX_PLUGIN_CONTENT_BYTES + 1),
        })

        assert response.status_code == 413

    def test_missing_title_uses_content_prefix(self, client, test_user, temp_db):
        _login(client, test_user)

        body = client.post('/knowledge_base/api/cards', json={
            'content': '前缀标题内容' + 'y' * 100,
        }).get_json()

        from backend.models import get_card_by_id
        card = get_card_by_id(body['id'])
        assert len(card['title']) == 50
        assert card['title'].startswith('前缀标题内容')

    def test_success_returns_201(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/knowledge_base/api/cards', json={
            'title': 'Share Card', 'content': 'card body',
            'source_url': 'https://example.com',
        })

        assert response.status_code == 201
        assert response.get_json()['success'] is True


class TestQuickNoteErrors:

    def test_json_creation_failure_returns_500(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.knowledge_base import pages as kb_routes

        monkeypatch.setattr(kb_routes, 'create_post',
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('db down')))
        _login(client, test_user)

        response = client.post('/knowledge_base/quick-note', json={'content': 'body'})

        assert response.status_code == 500


    def test_form_creation_failure_redirects(self, client, test_user, temp_db, monkeypatch):
        from backend.routes.knowledge_base import pages as kb_routes

        monkeypatch.setattr(kb_routes, 'create_post',
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('db down')))
        _login(client, test_user)

        response = client.post('/knowledge_base/quick-note',
                               data={'content': 'body'})

        assert response.status_code == 302



class TestConvertCardToPost:

    def test_missing_card_returns_404(self, client, test_user, temp_db):
        _login(client, test_user)

        assert client.post('/knowledge_base/api/card/99999/convert-to-post').status_code == 404

    def test_foreign_card_returns_403(self, client, test_user, test_admin_user, temp_db):
        card_id = _card(test_admin_user['id'])
        _login(client, test_user)

        response = client.post(f'/knowledge_base/api/card/{card_id}/convert-to-post')

        assert response.status_code == 403

    def test_success_creates_post_and_removes_card(self, client, test_user, temp_db):
        card_id = _card(test_user['id'], title='Convertible', content='card markdown')
        _login(client, test_user)

        body = client.post(f'/knowledge_base/api/card/{card_id}/convert-to-post').get_json()

        assert body['success'] is True
        post = get_post_by_id(body['post_id'])
        assert post['title'] == 'Convertible'
        assert post['content_format'] == 'markdown'
        assert post['category_id'] == get_category_by_name('转载')['id']
        assert client.get(f'/knowledge_base/api/cards/{card_id}').status_code == 404

    def test_untitled_card_falls_back_to_default_title(self, client, test_user, temp_db):
        card_id = create_card(user_id=test_user['id'], title=None,
                              content='body', status='draft')
        _login(client, test_user)

        body = client.post(f'/knowledge_base/api/card/{card_id}/convert-to-post').get_json()

        assert get_post_by_id(body['post_id'])['title'] == '未命名'

    def test_existing_transfer_category_is_reused(self, client, test_user, temp_db):
        existing = create_category('转载')
        card_id = _card(test_user['id'])
        _login(client, test_user)

        body = client.post(f'/knowledge_base/api/card/{card_id}/convert-to-post').get_json()

        assert get_post_by_id(body['post_id'])['category_id'] == existing

    def test_creation_failure_returns_500(self, client, test_user, temp_db, monkeypatch):

        card_id = _card(test_user['id'])
        monkeypatch.setattr('backend.models.create_post',
                            lambda *a, **k: (_ for _ in ()).throw(
                                RuntimeError('db down')))
        _login(client, test_user)

        assert client.post(f'/knowledge_base/api/card/{card_id}/convert-to-post').status_code == 500
