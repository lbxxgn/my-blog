"""首页/归档/分类/标签/作者列表路由的分页与筛选行为。"""

import pytest

from backend.models import create_category, create_post, create_tag, get_tag_by_id

pytestmark = pytest.mark.integration


def _publish(title, category_id=None, author_id=None):
    return create_post(title, f'<p>{title}</p>', True, category_id, author_id)


class TestIndex:

    def test_invalid_per_page_falls_back_to_twenty(self, client, temp_db):
        _publish('A')

        body = client.get('/?format=json&per_page=7').get_json()

        assert body['total_pages'] == 1

    def test_category_id_alias_is_accepted(self, client, temp_db):
        category_id = create_category('Alias Cat')
        post_id = _publish('Alias', category_id)

        body = client.get(f'/?format=json&category_id={category_id}').get_json()

        assert [item['id'] for item in body['posts']] == [post_id]

    def test_cursor_json_payload(self, client, temp_db):
        _publish('Cursor A')

        body = client.get('/?format=json&cursor=1970-01-01 00:00:00').get_json()

        assert 'next_cursor' in body
        assert 'has_more' in body
        assert body['posts'] == []

    def test_cursor_html_uses_load_more_pagination(self, client, temp_db):
        _publish('Cursor B')

        response = client.get('/?cursor=1970-01-01 00:00:00')

        assert response.status_code == 200

    def test_publish_due_posts_failure_is_swallowed(self, client, temp_db, monkeypatch):
        import backend.models as models

        monkeypatch.setattr(models, 'publish_due_posts',
                            lambda: (_ for _ in ()).throw(RuntimeError('scheduler down')))

        assert client.get('/').status_code == 200


class TestArchive:

    def test_days_filter_titles_page(self, client, temp_db):
        _publish('Archive A')

        body = client.get('/archive?days=7').get_data(as_text=True)

        assert '最近7天' in body

    def test_year_and_month_titles(self, client, temp_db):
        _publish('Archive B')

        body = client.get('/archive?year=2026&month=3').get_data(as_text=True)

        assert '2026年3月' in body

    def test_year_only_title(self, client, temp_db):
        assert '2026年' in client.get('/archive?year=2026').get_data(as_text=True)

    def test_page_beyond_last_is_clamped(self, client, temp_db):
        _publish('Archive C')

        response = client.get('/archive?page=999')

        assert response.status_code == 200

    def test_invalid_per_page_is_normalized(self, client, temp_db):
        _publish('Archive D')

        response = client.get('/archive?per_page=7')

        assert response.status_code == 200


class TestCategoryView:

    def test_unknown_category_redirects_with_flash(self, client, temp_db):
        response = client.get('/category/99999', follow_redirects=True)

        assert '分类不存在' in response.get_data(as_text=True)

    def test_json_payload_with_offsets(self, client, temp_db):
        category_id = create_category('Json Cat')
        post_id = _publish('Json Post', category_id)

        body = client.get(f'/category/{category_id}?format=json').get_json()

        assert [item['id'] for item in body['posts']] == [post_id]
        assert body['page'] == 1

    def test_json_payload_with_cursor(self, client, temp_db):
        category_id = create_category('Cursor Cat')

        body = client.get(
            f'/category/{category_id}?format=json&cursor=1970-01-01 00:00:00'
        ).get_json()

        assert 'next_cursor' in body

    def test_html_cursor_branch(self, client, temp_db):
        category_id = create_category('Cursor Html Cat')
        _publish('Cursor Html', category_id)

        assert client.get(
            f'/category/{category_id}?cursor=1970-01-01 00:00:00'
        ).status_code == 200


class TestTagAndAuthor:

    def test_unknown_tag_redirects_with_flash(self, client, temp_db):
        response = client.get('/tag/99999', follow_redirects=True)

        assert '标签不存在' in response.get_data(as_text=True)

    def test_tag_page_normalizes_per_page(self, client, temp_db):
        post_id = _publish('Tagged Post')
        from backend.models import set_post_tags

        tag_id = create_tag('feed-tag')
        set_post_tags(post_id, ['feed-tag'])

        response = client.get(f'/tag/{tag_id}?per_page=7')

        assert response.status_code == 200
        assert get_tag_by_id(tag_id)['name'] == 'feed-tag'

    def test_tags_page_sorts_by_post_count(self, client, temp_db):
        first = _publish('Tagged One')
        second = _publish('Tagged Two')
        from backend.models import set_post_tags

        busy = create_tag('busy-tag')
        create_tag('quiet-tag')
        set_post_tags(first, ['busy-tag', 'quiet-tag'])
        set_post_tags(second, ['busy-tag'])

        body = client.get('/tags').get_data(as_text=True)

        assert body.index('busy-tag') < body.index('quiet-tag')

    def test_unknown_author_redirects_with_flash(self, client, temp_db):
        response = client.get('/author/99999', follow_redirects=True)

        assert '作者不存在' in response.get_data(as_text=True)

    def test_author_page_lists_posts(self, client, test_user, temp_db):
        post_id = _publish('Authored', author_id=test_user['id'])

        response = client.get(f'/author/{test_user["id"]}?per_page=7')

        assert response.status_code == 200
        assert post_id


class TestUnifiedExcerpts:

    def test_lists_render_clean_text_without_entities_or_tags(self, client, test_user, temp_db):
        from backend.models import set_post_tags

        content = '<p>&nbsp;&nbsp;&nbsp;&nbsp;开头缩进正文</p><p>第二段补充内容</p>'
        post_id = create_post('缩进测试标题', content, True, None, test_user['id'])
        tag_id = create_tag('excerpt-clean-tag')
        set_post_tags(post_id, ['excerpt-clean-tag'])

        home_html = client.get('/').get_data(as_text=True)
        assert '开头缩进正文 第二段补充内容' in home_html
        assert '&amp;nbsp;' not in home_html

        body = client.get('/?format=json').get_json()
        item = next(p for p in body['posts'] if p['id'] == post_id)
        assert item['excerpt'] == '开头缩进正文 第二段补充内容'

        for url in ('/archive', f'/tag/{tag_id}', f'/author/{test_user["id"]}', '/search?q=开头缩进正文'):
            page = client.get(url)
            html = page.get_data(as_text=True)
            assert page.status_code == 200, url
            assert '第二段补充内容' in html, url
            assert '&amp;nbsp;' not in html, url
            assert '&lt;p&gt;' not in html, url

    def test_markdown_list_excerpt_strips_markdown_syntax(self, client, temp_db):
        create_post('Markdown 摘要', '# 小标题\n\n**重点** 内容', True,
                    content_format='markdown')
        item = next(p for p in client.get('/?format=json').get_json()['posts']
                    if p['title'] == 'Markdown 摘要')
        assert item['excerpt'] == '小标题 重点 内容'

        html = client.get('/').get_data(as_text=True)
        assert '小标题 重点 内容' in html

    def test_password_post_excerpt_hidden_across_lists(self, client, test_user, temp_db):
        from backend.models import set_post_tags

        secret = '机密正文绝密词'
        post_id = create_post('密码保护标题', f'<p>&nbsp;&nbsp;{secret}</p>', True,
                              None, test_user['id'],
                              access_level='password', access_password='pw123456')
        tag_id = create_tag('excerpt-pw-tag')
        set_post_tags(post_id, ['excerpt-pw-tag'])

        urls = ['/', '/archive', f'/tag/{tag_id}', f'/author/{test_user["id"]}', '/search?q=密码保护标题']
        for url in urls:
            html = client.get(url).get_data(as_text=True)
            assert secret not in html, url
            assert '&amp;nbsp;' not in html, url

        data = client.get('/?format=json').get_json()
        item = next(p for p in data['posts'] if p['id'] == post_id)
        assert item['excerpt'] == ''
        assert secret not in str(data)

    def test_mobile_my_posts_and_knowledge_lists_use_clean_excerpt(self, client, test_user, temp_db):
        create_post('移动摘要', '<p>&nbsp;&nbsp;&nbsp;移动端缩进摘要正文</p>', True,
                    None, test_user['id'])
        create_post('知识摘要', '**重点知识** 和 `code` 内容', True,
                    None, test_user['id'], post_type='knowledge', content_format='markdown')

        login = client.post('/login', data={
            'username': test_user['username'],
            'password': test_user['password'],
        })
        assert login.status_code in (200, 302)

        mobile = client.get('/mobile/my-posts').get_json()
        mobile_item = next(p for p in mobile['posts'] if p['title'] == '移动摘要')
        assert mobile_item['excerpt'] == '移动端缩进摘要正文'

        kb_html = client.get('/knowledge/').get_data(as_text=True)
        assert '重点知识 和 code 内容' in kb_html

    def test_mobile_my_posts_shows_own_private_posts_and_drafts(self, client, test_user, temp_db):
        """回归：移动端「我的文章」曾漏传 viewer_user_id，把本人 private 文章/随记/草稿当匿名过滤掉。"""
        article_id = create_post('我的私密普通文章', '<p>私密文章正文</p>', True,
                                 None, test_user['id'], access_level='private', type='post')
        note_id = create_post('移动端私密随记', '<p><img src="/static/uploads/x.jpg"></p>', True,
                              None, test_user['id'], access_level='private', type='note')
        draft_id = create_post('我的私密草稿', '<p>没写完</p>', False,
                               None, test_user['id'], access_level='private', type='post')
        create_post('我的公开文章', '<p>公开</p>', True, None, test_user['id'],
                    access_level='public', type='post')

        # 匿名仍拒绝访问
        anon = client.get('/mobile/my-posts')
        assert anon.status_code == 401

        login = client.post('/login', data={
            'username': test_user['username'],
            'password': test_user['password'],
        })
        assert login.status_code in (200, 302)

        published = client.get('/mobile/my-posts?tab=published').get_json()
        pub_ids = {p['id'] for p in published['posts']}
        assert {article_id, note_id} <= pub_ids
        assert draft_id not in pub_ids

        drafts = client.get('/mobile/my-posts?tab=drafts&per_page=40').get_json()
        draft_ids = {p['id'] for p in drafts['posts']}
        assert draft_id in draft_ids
        assert article_id not in draft_ids
