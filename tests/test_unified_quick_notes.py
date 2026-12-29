"""合并进手机「+」统一笔记体系的端到端集成测试（统一存储、首页私密标、时间线合并、语音只转文字）。"""

import io

from backend.models import create_post
from backend.models.agent_platform import add_journal_entry
from backend.models.db import get_db_context
from backend.services.agent.notes import create_quick_note, list_unified_notes
from backend.services.agent.search import get_timeline
from backend.services.agent.tools import execute_agent_tool
import json


def _login(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user['id']
        sess['username'] = user['username']
        sess['role'] = user.get('role', 'author')


class TestUnifiedPlusNote:

    def test_admin_new_note_type_skips_ai_title_and_shows_private_badge_to_owner_only(self, client, test_user):
        uid = test_user['id']
        _login(client, test_user)
        resp = client.post(
            '/admin/new',
            data={
                'content': '<p>手机加号写的私密随记暗号梧桐叶</p>',
                'is_published': 'true',
                'access_level': 'private',
                'type': 'note',
                'kind': 'moment',
                'mood': '平静',
            },
            headers={'X-Requested-With': 'XMLHttpRequest'},
        )
        assert resp.status_code == 200 and resp.get_json()['success'] is True
        pid = resp.get_json()['post_id']
        with get_db_context() as conn:
            row = conn.execute('SELECT type, access_level, is_published, metadata FROM posts WHERE id=?', (pid,)).fetchone()
            ai_tasks = conn.execute("SELECT COUNT(*) FROM background_tasks WHERE kind='ai_title' AND payload LIKE ?", (f'%"post_id": {pid}%',)).fetchone()[0]
        assert row['type'] == 'note' and row['access_level'] == 'private' and row['is_published'] == 1
        assert ai_tasks == 0
        assert '平静' in (row['metadata'] or '')

        own_html = client.get('/').get_data(as_text=True)
        assert '私密' in own_html and '手机加号写的私密随记暗号梧桐叶' in own_html

        # 外人不登录看不到私密随记正文
        with client.session_transaction() as sess:
            sess.clear()
        anon_html = client.get('/').get_data(as_text=True)
        assert '手机加号写的私密随记暗号梧桐叶' not in anon_html

    def test_public_note_visible_to_anonymous_and_gets_note_badge(self, client, test_user):
        pid = create_post('公开动态笔记标题', '<p>公开测试动态梧桐桥</p>', True, None, test_user['id'],
                          access_level='public', type='note', post_type='blog')
        with client.session_transaction() as sess:
            sess.clear()
        html = client.get('/').get_data(as_text=True)
        assert '公开测试动态梧桐桥' in html and '笔记' in html

    def test_mobile_editor_markup_available_on_agent_and_home_but_not_anonymous(self, client, test_user):
        _login(client, test_user)
        for path in ('/', '/agent'):
            html = client.get(path).get_data(as_text=True)
            assert 'id="mobileEditorPanel"' in html and 'id="mobileEditorAccessSeg"' in html and 'id="mobileEditorVoiceBtn"' in html
        agent_html = client.get('/agent').get_data(as_text=True)
        # /agent 不再有独立的重复输入框
        assert 'id="journal-input"' not in agent_html
        assert 'id="open-quick-note-btn"' in agent_html
        # 首页不再有横幅式第二入口
        home_html = client.get('/').get_data(as_text=True)
        assert '随手记一句（私密随记）' not in home_html

        with client.session_transaction() as sess:
            sess.clear()
        anon_agent = client.get('/agent')
        assert anon_agent.status_code in (301, 302)


class TestUnifiedTimelineAndTools:

    def test_unified_list_and_timeline_merge_legacy_and_new_without_dup(self, test_user):
        uid = test_user['id']
        legacy_id, _ = add_journal_entry(uid, '早前用 journal 表存的记录', entry_date='2026-12-28')
        note_id, _ = create_quick_note(uid, '合并后新存的私密笔记', entry_date='2026-12-28')

        items = list_unified_notes(uid, start_date='2026-12-28', end_date='2026-12-28', limit=20)
        origins = sorted((i['origin'], i['id']) for i in items)
        assert ('journal', legacy_id) in origins and ('post', note_id) in origins
        assert len([i for i in items if i['clean_text'] == '合并后新存的私密笔记']) == 1

        tl = get_timeline(uid, '2026-12-28', '2026-12-28', limit=50)
        note_hits = [t for t in tl if t['source_type'] == 'note' and t['id'] == note_id]
        assert len(note_hits) == 1 and note_hits[0]['url'] == f'/post/{note_id}'

    def test_patch_respects_origin_when_ids_overlap(self, test_user):
        uid = test_user['id']
        # 造出 posts 笔记 id 与 journal_entries id 相同的场景，验证 origin 路由不串表
        pid, _ = create_quick_note(uid, '笔记初稿', entry_date='2026-12-28')
        jid, _ = add_journal_entry(uid, '日记初稿', entry_date='2026-12-27')
        with get_db_context() as conn:
            conn.execute('UPDATE journal_entries SET id = ? WHERE id = ?', (pid, jid))

        from backend.services.agent.notes import update_quick_note
        u1 = update_quick_note(uid, pid, origin='post', content='只改笔记表')
        u2 = update_quick_note(uid, pid, origin='journal', content='只改日记表')
        assert u1['clean_text'] == '只改笔记表'
        assert u2['clean_text'] == '只改日记表'

    def test_agent_create_journal_writes_unified_private_note_and_tool_search_finds_it(self, test_user):
        from werkzeug.security import generate_password_hash
        from backend.models import create_user
        other_uid = create_user(username='other_priv', password_hash=generate_password_hash('x'), role='author')
        uid = test_user['id']
        create_post('其他用户密码文', '<p>蓝色水仙花暗号</p>', True, None, other_uid, access_level='password')

        out, rec = execute_agent_tool(uid, 'create_journal', {'content': '今天我在阳台种下了蓝色水仙花种球。'})
        d = json.loads(out)
        assert d['ok'] is True
        with get_db_context() as conn:
            row = conn.execute('SELECT type, access_level FROM posts WHERE id=?', (d['entry_id'],)).fetchone()
        assert row['type'] == 'note' and row['access_level'] == 'private'

        # 工具替本人搜索能搜到自己的私密笔记
        s_out, _ = execute_agent_tool(uid, 'search_records', {'query': '蓝色水仙花 种球', 'scope': 'blog'})
        sd = json.loads(s_out)
        assert any(item['id'] == d['entry_id'] for item in sd.get('results', []))

        # 同一查询在默认 companion public scope 下不会暴露私密内容
        from backend.services.agent.search import search_records
        public_only = search_records(uid, '蓝色水仙花 种球', scopes=['blog'], limit=10, companion_scope=True)
        assert all(item['id'] != d['entry_id'] for item in public_only)


class TestTranscribeOnly:

    def test_transcribe_returns_text_and_writes_nothing_to_db(self, client, test_user, monkeypatch):
        monkeypatch.setattr('backend.ai_services.asr.transcribe_audio',
                            lambda path, user_id=None, config=None: '嗯今天嗓子有点疼但是把报告写完了')
        monkeypatch.setattr('backend.ai_services.asr.structure_journal_transcript',
                            lambda uid, raw, provider=None: ({'clean_text': '今天嗓子有点疼，但是把报告写完了。', 'mood': '疲惫', 'energy': 2, 'tags': ['工作']}, {}))
        _login(client, test_user)
        before_notes = len(list_unified_notes(test_user['id'], limit=100))

        resp = client.post('/api/agent/transcribe', data={'audio': (io.BytesIO(b'audio-bytes'), 'talk.webm'), 'structure': '1'},
                           content_type='multipart/form-data')
        assert resp.status_code == 200
        body = resp.get_json()
        assert body['clean_text'].startswith('今天嗓子有点疼') and body['mood'] == '疲惫'
        assert len(list_unified_notes(test_user['id'], limit=100)) == before_notes
