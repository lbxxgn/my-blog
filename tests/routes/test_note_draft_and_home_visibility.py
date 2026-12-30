"""草稿状态化、快照层隔离、随记标题锁定与首页/越权可见性测试。"""
import pytest

from backend.models import create_post, get_post_by_id

pytestmark = pytest.mark.integration


def _login(client, user):
    client.post('/login', data={'username': user['username'], 'password': user['password']})


class TestNoteDraftStateAndSnapshotSeparation:

    def test_modal_save_draft_creates_real_posts_draft_not_local_only(self, client, test_user):
        _login(client, test_user)
        # 模拟弹窗「存草稿」：is_published 为 '0'，type='note'，不传 access_level 默认 private
        r = client.post('/admin/new', data={
            'title': '', 'content': '<p>这是一条还没写完的随记草稿内容</p>',
            'type': 'note', 'is_published': '0',
        }, headers={'X-Requested-With': 'XMLHttpRequest'})
        assert r.status_code == 200
        body = r.get_json()
        assert body['is_published'] is False and body['type'] == 'note' and body['content_kind'] == 'note'

        post = get_post_by_id(body['post_id'])
        assert post['is_published'] == 0 and post['type'] == 'note'
        assert post['access_level'] == 'private'
        # 标题按弹窗 paragraph 规则生成
        assert post['title']

        # 草稿箱能查到，已记下时间线查不到
        drafts = client.get('/api/agent/journal?status=draft').get_json()['entries']
        published = client.get('/api/agent/journal').get_json()['entries']
        assert any(e['id'] == post['id'] for e in drafts)
        assert not any(e['id'] == post['id'] for e in published)

        # PATCH 点「记下」后转为已记下
        r2 = client.patch(f"/api/agent/journal/{post['id']}", json={'is_published': True})
        assert r2.status_code == 200
        assert get_post_by_id(post['id'])['is_published'] == 1

    def test_autosave_snapshots_never_show_up_as_business_drafts(self, client, test_user):
        _login(client, test_user)
        pub_id = create_post('已发布的正式文章', '<p>线上内容</p>', is_published=True,
                             author_id=test_user['id'], access_level='public')
        # 新建未落库内容（post_id=None）拒绝写服务端快照
        r_bad = client.post('/api/drafts', json={'post_id': None, 'title': '隐形草稿', 'content': '隐形内容'})
        assert r_bad.status_code == 400

        # 已发布文章的未提交快照写 drafts 表成功
        r_snap = client.post('/api/drafts', json={
            'post_id': pub_id, 'title': '改了一半的标题XYZ', 'content': '<p>还没点保存的新段落XYZ</p>',
            'device_token': 'dev-test-1',
        })
        assert r_snap.status_code == 200

        # 后台草稿筛选列表只查 posts.is_published=0，不出现快照内容
        dash = client.get('/admin/?status=draft').get_data(as_text=True)
        assert '改了一半的标题XYZ' not in dash
        # 随记草稿箱接口也不出现快照
        note_drafts = client.get('/api/agent/journal?status=draft').get_json()['entries']
        assert not any('改了一半的标题XYZ' in (e.get('title') or '') for e in note_drafts)
        # 线上正文未被快照覆盖
        assert get_post_by_id(pub_id)['content'] == '<p>线上内容</p>'

    def test_manual_title_locked_when_updating_note_content(self, client, test_user):
        from backend.services.agent.notes import create_quick_note, update_quick_note
        pid, _ = create_quick_note(test_user['id'], '原始正文内容足够六个字',
                                   title='我专门起的标题', title_rule='paragraph')
        update_quick_note(test_user['id'], pid, content='后来把正文完全重写了一遍新内容')
        assert get_post_by_id(pid)['title'] == '我专门起的标题'

    def test_convert_note_creates_draft_article_without_publishing(self, client, test_user):
        from backend.services.agent.notes import create_quick_note
        _login(client, test_user)
        pid, _ = create_quick_note(test_user['id'], '一句随手记的私密随记内容，想转成文章。',
                                   access_level='private')
        r = client.post(f'/admin/convert-note/{pid}')
        assert r.status_code == 302
        assert f'/admin/edit/{pid}' in r.headers['Location']
        post = get_post_by_id(pid)
        assert post['type'] == 'post' and post['is_published'] == 0 and post['publish_at'] is None

    def test_note_never_enqueues_ai_title_task(self, client, test_user, monkeypatch):
        from backend.services import task_queue
        enqueued = []
        monkeypatch.setattr(task_queue, 'enqueue', lambda *a, **kw: enqueued.append((a, kw)))
        _login(client, test_user)
        r = client.post('/admin/new', data={
            'title': '', 'content': 'AI 不应该改写这条随记的标题',
            'type': 'note', 'is_published': '1',
        }, headers={'X-Requested-With': 'XMLHttpRequest'})
        assert r.status_code == 200
        assert not any(a[0][0] == 'ai_title' for a in enqueued if a and a[0])


class TestPrivateNoteVisibilityBoundaries:

    def test_owner_home_shows_private_note_but_anonymous_and_others_cannot_see(self, client, test_user, test_admin_user):
        from backend.services.agent.notes import create_quick_note
        from backend.models import create_user
        from werkzeug.security import generate_password_hash
        from backend.models import set_post_tags

        secret_marker = '梧桐密语987654'
        pid, _ = create_quick_note(test_user['id'], f'{secret_marker} 这是只属于自己的私密随记正文内容。')
        set_post_tags(pid, ['专属标签'])

        # 本人登录首页可见，带「随记」徽标
        _login(client, test_user)
        home = client.get('/').get_data(as_text=True)
        assert secret_marker in home
        assert '随记' in home

        # 匿名首页不可见
        anon_client = client.application.test_client()
        assert secret_marker not in anon_client.get('/').get_data(as_text=True)
        assert secret_marker not in anon_client.get('/search?q=梧桐密语').get_data(as_text=True)
        # 匿名访问详情页 404（private 非作者）
        assert anon_client.get(f'/post/{pid}').status_code in (403, 404, 302)

        # 另一个普通用户登录后首页与搜索也不可见（注意 test_admin_user 是 admin，private 对 admin 可见，用普通 role=author）
        other_id = create_user(username='other_author_x', password_hash=generate_password_hash('Passw0rd!123', method='pbkdf2:sha256'), role='author')
        other_client = client.application.test_client()
        other_client.post('/login', data={'username': 'other_author_x', 'password': 'Passw0rd!123'})
        assert secret_marker not in other_client.get('/').get_data(as_text=True)
        assert secret_marker not in other_client.get('/search?q=梧桐密语').get_data(as_text=True)

    def test_adjacent_posts_excludes_notes_even_if_public(self, test_user):
        from backend.models import get_adjacent_posts
        art_before = create_post('上一篇正常文章', '<p>正文</p>', is_published=True,
                                 author_id=test_user['id'], access_level='public')
        pub_note_id = create_post('公开的随记也不进上下篇', '<p>随记正文</p>', is_published=True,
                                  author_id=test_user['id'], access_level='public', type='note')
        art_after = create_post('下一篇正常文章', '<p>正文</p>', is_published=True,
                                author_id=test_user['id'], access_level='public')
        # art_after 的前一篇应该跳过夹在中间的 pub_note_id，直接到 art_before
        adj_after = get_adjacent_posts(art_after)
        assert adj_after['prev']['id'] == art_before
        assert art_before < pub_note_id < art_after

        art_mid = create_post('中间正常文章', '<p>正文</p>', is_published=True,
                              author_id=test_user['id'], access_level='public')
        adj2 = get_adjacent_posts(art_mid)
        ids2 = {v['id'] for k in ('prev', 'next') if (v := adj2.get(k))}
        assert pub_note_id not in ids2
