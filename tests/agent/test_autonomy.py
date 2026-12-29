"""智能体自主性（038）：周期提醒、自定义周期任务、发布确认令牌与新增检索/写工具测试。"""

import json
from datetime import datetime, timedelta

import pytest

from backend.models import create_post, get_db_context
from backend.models.agent_platform import (
    add_agent_reminder,
    add_scheduled_task,
    compute_next_remind_utc,
    consume_agent_confirmation,
    create_agent_confirmation,
    delete_scheduled_task,
    get_agent_reminder,
    get_scheduled_task,
    list_scheduled_tasks,
    update_agent_reminder_status,
    update_scheduled_task,
)
from backend.services.agent.tools import execute_agent_tool, tool_specs_for_turn
from backend.utils.timezone import utc_to_local


class _ToolFakeProvider:
    SUPPORTS_CHAT_TOOLS = True
    model = 'fake-chat'

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def chat_messages(self, messages, **kwargs):
        self.calls.append({'messages': list(messages), 'kwargs': kwargs})
        item = self.script.pop(0) if self.script else {'text': '好的'}
        return item

    def generate_text(self, prompt, **kwargs):
        self.calls.append({'prompt': prompt, 'kwargs': kwargs})
        item = self.script.pop(0) if self.script else {'text': '好的'}
        return item


def _login(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user['id']
        sess['username'] = user['username']


def test_migration_038_idempotent(temp_db):
    from backend.migrations.migrate_agent_autonomy import migrate
    migrate()
    with get_db_context() as conn:
        cols = {r['name'] for r in conn.execute('PRAGMA table_info(agent_reminders)').fetchall()}
        assert {'repeat_type', 'repeat_weekdays', 'last_sent_at'}.issubset(cols)


class TestRepeatReminders:
    def test_next_remind_utc_daily_and_weekly(self):
        # 首次本地 2026-12-28 08:00（周一），当前 UTC 2026-12-28 02:00（本地 10:00）
        first_utc = '2026-12-28 00:00:00'
        now_utc = datetime(2026, 12, 28, 2, 0, 0)
        nxt_daily = compute_next_remind_utc(first_utc, 'daily', [], now_utc=now_utc)
        assert utc_to_local(nxt_daily, fmt='%Y-%m-%d %H:%M') == '2026-12-29 08:00'

        nxt_weekly = compute_next_remind_utc(first_utc, 'weekly', [0, 2], now_utc=now_utc)
        assert utc_to_local(nxt_weekly, fmt='%Y-%m-%d %H:%M') == '2026-12-30 08:00'

        # 恰好到点时下一次也严格在明天
        nxt_tomorrow = compute_next_remind_utc(first_utc, 'daily', [], now_utc=datetime(2026, 12, 28, 0, 0, 0))
        assert utc_to_local(nxt_tomorrow, fmt='%Y-%m-%d %H:%M') == '2026-12-29 08:00'

    def test_daily_reminder_reschedules_after_dispatch(self, temp_db, test_user, monkeypatch):
        uid = test_user['id']
        from backend.utils.timezone import local_now
        now_local = local_now().strftime('%Y-%m-%d %H:%M:%S')
        past_local = (datetime.strptime(now_local, '%Y-%m-%d %H:%M:%S') - timedelta(minutes=1)).strftime('%Y-%m-%d %H:%M')
        rid, created = add_agent_reminder(uid, '喝水', past_local, repeat_type='daily')
        assert created
        rem = get_agent_reminder(rid)
        assert rem['repeat_type'] == 'daily' and rem['repeat_label'] == '每天'
        old_utc = rem['remind_at']

        from backend.services.agent.scheduler import tick_due_jobs
        from backend.services.task_queue import run_pending_tasks
        monkeypatch.setattr('backend.services.agent.notify.send_user_notification',
                            lambda *a, **kw: {'sent': True})
        counts = tick_due_jobs()
        assert counts['reminders_queued'] == 1
        run_pending_tasks(None, max_tasks=5)

        after = get_agent_reminder(rid)
        assert after['status'] == 'pending'
        assert after['remind_at'] > old_utc
        assert after['last_sent_at']
        assert utc_to_local(after['remind_at'], fmt='%Y-%m-%d %H:%M') > utc_to_local(now_local, fmt='%Y-%m-%d %H:%M')
        assert update_agent_reminder_status(uid, rid, 'cancelled')

    def test_tool_schedule_weekly_past_time_rolls_forward(self, temp_db, test_user):
        uid = test_user['id']
        out, rec = execute_agent_tool(uid, 'schedule_reminder', {
            'content': '每周一三五拉伸', 'remind_at': '2020-01-06 07:30',
            'repeat_type': 'weekly', 'repeat_weekdays': [0, 2, 4],
        })
        data = json.loads(out)
        assert data['ok'], out
        assert data['repeat_type'] == 'weekly'
        assert '每周' in data['repeat_label']
        assert rec['action'] == 'reminder'
        assert data['remind_at'] > datetime.now().strftime('%Y-%m-%d')


class TestScheduledTasks:
    def test_crud_and_tick_once(self, temp_db, test_user, app_with_aliases):
        uid = test_user['id']
        tid = add_scheduled_task(
            uid, '晨报选题', '看看我昨天记了什么，给我三个选题建议',
            repeat_type='daily', time_of_day='09:00', push_enabled=False,
        )
        assert get_scheduled_task(uid, tid)['title'] == '晨报选题'
        assert len(list_scheduled_tasks(uid)) == 1
        updated = update_scheduled_task(uid, tid, time_of_day='09:30', weekdays=[1])
        assert updated['time_of_day'] == '09:30'
        with pytest.raises(ValueError):
            update_scheduled_task(uid, tid, time_of_day='25:99')

        # 09:45 本地已到点：触发一次入队，第二次不重复
        from backend.services.agent.scheduler import tick_due_jobs
        fake_local = datetime(2026, 12, 29, 9, 45, 0)  # 周二
        c1 = tick_due_jobs(now_local=fake_local)
        assert c1['custom_tasks_queued'] == 1
        c2 = tick_due_jobs(now_local=fake_local)
        assert c2['custom_tasks_queued'] == 0

        with get_db_context() as conn:
            row = conn.execute("SELECT payload FROM background_tasks WHERE kind='agent_scheduled_task'").fetchone()
        payload = json.loads(row['payload'])
        assert payload['task_id'] == tid and payload['user_id'] == uid

        # 清理该任务防干扰后续
        assert delete_scheduled_task(uid, tid)

    def test_weekly_task_only_on_matching_weekday(self, temp_db, test_user):
        uid = test_user['id']
        add_scheduled_task(
            uid, '周一复盘', '复盘上周', repeat_type='weekly',
            time_of_day='08:00', weekdays=[0], push_enabled=False,
        )
        from backend.services.agent.scheduler import tick_due_jobs
        # 周二 09:00 不触发
        c_tue = tick_due_jobs(now_local=datetime(2026, 12, 29, 9, 0, 0))
        assert c_tue['custom_tasks_queued'] == 0
        # 下周一 08:30 触发
        c_mon = tick_due_jobs(now_local=datetime(2026, 12, 28, 8, 30, 0))
        assert c_mon['custom_tasks_queued'] == 1

    def test_run_custom_task_writes_chat_pushes_and_audits(self, temp_db, test_user, monkeypatch):
        from backend.services.agent import autonomy

        uid = test_user['id']
        tid = add_scheduled_task(uid, '晚安小结', '总结今天值得记的一件事', push_enabled=True)
        fake = _ToolFakeProvider([
            {'text': '', 'tool_calls': [
                {'id': 'c1', 'function': {'name': 'create_journal', 'arguments': json.dumps({'content': '今天把周期任务调通了'})}},
            ]},
            {'text': '今天你把周期任务调通了，节奏比昨天稳。', 'tool_calls': []},
        ])
        pushes = []
        monkeypatch.setattr(autonomy, 'send_user_notification',
                            lambda u, title, body, **kw: pushes.append((title, body)) or {'sent': True})
        res = autonomy.run_custom_scheduled_task(uid, tid, provider=fake)
        assert res['success'] and not res['silent'] and res['message_id']
        assert len(pushes) == 1 and '晚安小结' in pushes[0][0]

        from backend.models import get_or_create_general_conversation, list_companion_messages
        conv = get_or_create_general_conversation(uid)
        msgs = [m for m in list_companion_messages(conv['id'], limit=20)
                if (m.get('meta') or {}).get('custom_task_id') == tid]
        assert msgs and '周期任务调通' in msgs[-1]['content']
        from backend.models.agent_platform import list_agent_runs
        runs = list_agent_runs(uid, run_type='scheduled_task', limit=5)
        assert runs and runs[0]['status'] == 'ok'

    def test_silent_token_stays_quiet(self, temp_db, test_user, monkeypatch):
        from backend.services.agent import autonomy
        uid = test_user['id']
        tid = add_scheduled_task(uid, '安静任务', '没有新内容就不打扰', push_enabled=True)
        fake = _ToolFakeProvider([{'text': autonomy.SILENT_TOKEN, 'tool_calls': []}])
        pushes = []
        monkeypatch.setattr(autonomy, 'send_user_notification',
                            lambda *a, **kw: pushes.append(a) or {'sent': True})
        res = autonomy.run_custom_scheduled_task(uid, tid, provider=fake)
        assert res['success'] and res['silent'] and res['message_id'] is None
        assert pushes == []


class TestConfirmPublishAndTools:
    def test_confirmation_publish_flow(self, client, temp_db, test_user, test_admin_user):
        uid = test_user['id']
        pid = create_post('待发布草稿标题', '# 正文\n内容', False, None, uid,
                          access_level='private', post_type='blog', content_format='markdown')
        out, rec = execute_agent_tool(uid, 'prepare_publish', {'post_id': pid})
        data = json.loads(out)
        assert data['ok'] and rec['action'] == 'confirm_publish'

        from backend.models import get_post_by_id
        row = get_post_by_id(pid)
        assert row['is_published'] == 0  # 工具绝不直接发布

        token = data['confirmation_token']
        # 未登录不能执行
        resp_anon = client.post(f'/api/agent/confirmations/{token}/execute')
        assert resp_anon.status_code in (302, 401)
        # 他人不能消费（且不烧掉主人令牌）
        _login(client, test_admin_user)
        resp_other = client.post(f'/api/agent/confirmations/{token}/execute')
        assert resp_other.status_code == 400
        # 本人执行成功
        _login(client, test_user)
        resp = client.post(f'/api/agent/confirmations/{token}/execute')
        assert resp.status_code == 200, resp.get_data(as_text=True)
        body = resp.get_json()
        assert body['success'] and body['post_url'] == f'/post/{pid}'
        assert get_post_by_id(pid)['is_published'] == 1
        # 令牌一次性：再次使用失败
        again = client.post(f'/api/agent/confirmations/{token}/execute')
        assert again.status_code == 400

    def test_expired_confirmation_rejected(self, temp_db, test_user):
        uid = test_user['id']
        token = create_agent_confirmation(uid, 'publish_post', 999, ttl_minutes=30)
        with get_db_context() as conn:
            conn.execute("UPDATE agent_confirmations SET expires_at = '2020-01-01 00:00:00' WHERE token = ?", (token,))
        assert consume_agent_confirmation(uid, token) is None

    def test_annotation_tag_and_linked_notes_search(self, temp_db, test_user, test_admin_user):
        from backend.services.agent.search import get_full_document, search_records
        from backend.models import set_post_tags
        uid = test_user['id']
        other_uid = test_admin_user['id']

        p1 = create_post('关联起点文章', '<p>正文提到量子引力以外的词</p>', True, None, uid)
        p2 = create_post('被链接目标', '<p>热力学与信息论</p>', True, None, uid)
        set_post_tags(p1, ['物理学', '深度阅读'])
        with get_db_context() as conn:
            conn.execute(
                'INSERT INTO note_links (source_post_id, target_post_id, link_text) VALUES (?, ?, ?)',
                (p1, p2, '热力学'),
            )
            cur = conn.execute(
                "INSERT INTO card_annotations (user_id, source_url, annotation_text, note) VALUES (?, ?, ?, ?)",
                (uid, 'https://example.com/quantum', '薛定谔猫的思想实验摘要', '这与观测者效应有关'),
            )
            ann_id = cur.lastrowid
            conn.execute(
                "INSERT INTO card_annotations (user_id, source_url, annotation_text, note) VALUES (?, ?, ?, ?)",
                (other_uid, 'https://evil.example', '别人的绝密批注代号紫罗兰', '不可见'),
            )

        hits = search_records(uid, '观测者效应', scopes=['annotation'], limit=5)
        assert any(h['source_type'] == 'annotation' and h['id'] == ann_id for h in hits)
        all_hits = search_records(uid, '薛定谔猫', scopes=['all'], limit=10)
        assert any(h['source_type'] == 'annotation' and h['id'] == ann_id for h in all_hits)
        leak = search_records(uid, '紫罗兰', scopes=['annotation'], limit=5)
        assert leak == []

        tag_hits = search_records(uid, '正文提到', scopes=['blog'], tag='深度阅读', limit=5)
        assert any(h['id'] == p1 for h in tag_hits)
        no_tag_hits = search_records(uid, '正文提到', scopes=['blog'], tag='不存在的标签xyz', limit=5)
        assert no_tag_hits == []

        doc = get_full_document(uid, 'blog', p1)
        assert doc['tags'] == ['深度阅读', '物理学'] or set(doc['tags']) == {'物理学', '深度阅读'}
        assert any(ln['id'] == p2 for ln in doc.get('linked_notes', []))

        ann_doc = get_full_document(uid, 'annotation', ann_id)
        assert ann_doc and '薛定谔猫' in ann_doc['content']
        assert get_full_document(other_uid, 'annotation', ann_id) is None

    def test_update_and_organize_document_permissions_and_revision(self, temp_db, test_user, test_admin_user):
        from backend.services.agent.notes import create_quick_note
        uid = test_user['id']
        nid, _ = create_quick_note(uid, '原始随记内容', kind='moment')
        pub_pid = create_post('已发布正式文章', '<p>公开正文</p>', True, None, uid)

        # 追加笔记成功且留快照
        out, rec = execute_agent_tool(uid, 'update_document', {
            'id': nid, 'post_type': 'blog', 'mode': 'append', 'content': '后来补充的一句。',
        })
        d = json.loads(out)
        assert d['ok'], out and rec['action'] == 'update_doc'
        with get_db_context() as conn:
            row = conn.execute('SELECT content FROM posts WHERE id = ?', (nid,)).fetchone()
            rev_cnt = conn.execute('SELECT COUNT(*) AS c FROM post_revisions WHERE post_id = ?', (nid,)).fetchone()
        assert '原始随记内容' in row['content'] and '后来补充的一句' in row['content']
        assert rev_cnt['c'] >= 1

        # 拒绝覆盖已发布正式文章
        out_pub, _ = execute_agent_tool(uid, 'update_document', {
            'id': pub_pid, 'mode': 'replace', 'content': '恶意覆盖',
        })
        assert not json.loads(out_pub)['ok']

        # 拒绝改别人的草稿
        other_pid = create_post('别人草稿', 'abc', False, None, test_admin_user['id'], access_level='private')
        out_other, _ = execute_agent_tool(uid, 'update_document', {
            'id': other_pid, 'mode': 'replace', 'content': '篡改',
        })
        assert not json.loads(out_other)['ok']

        # organize_document 改标签与分类
        org_out, _ = execute_agent_tool(uid, 'organize_document', {'id': nid, 'tags': ['新标签A', '新标签B']})
        assert json.loads(org_out)['ok']
        with get_db_context() as conn:
            names = [r['name'] for r in conn.execute(
                'SELECT t.name FROM tags t JOIN post_tags pt ON pt.tag_id = t.id WHERE pt.post_id = ? ORDER BY t.name',
                (nid,),
            ).fetchall()]
        assert names == ['新标签A', '新标签B']


class TestWebFetch:
    def test_ssrf_blocks_literal_private_and_redirect_to_private(self, monkeypatch):
        from backend.services.agent import webfetch
        from backend.ai_services.url_guard import UnsafeBaseUrlError

        with pytest.raises(UnsafeBaseUrlError):
            webfetch.fetch_web_page('http://127.0.0.1/admin')
        with pytest.raises(UnsafeBaseUrlError):
            webfetch.fetch_web_page('http://169.254.169.254/latest/meta-data')

        monkeypatch.setattr(
            webfetch, '_fetch_once',
            lambda url: (302, {'Location': 'http://127.0.0.1/secret'}, b'', ''),
        )
        with pytest.raises(UnsafeBaseUrlError):
            webfetch.read_web_page_chunk('https://public.example.com/start')

    def test_extracts_text_wraps_untrusted_and_pages(self, monkeypatch):
        from backend.services.agent import webfetch
        html = (
            '<html><head><title>测试文章标题</title></head><body>'
            '<nav>导航菜单广告</nav><script>alert(1)</script>'
            '<article><p>第一段核心内容阿尔法。</p><p>第二段细节贝塔。</p></article>'
            '</body></html>'
        ).encode('utf-8')
        monkeypatch.setattr(webfetch, '_fetch_once', lambda url: (200, {}, html, 'text/html; charset=utf-8'))
        webfetch._CACHE.clear()
        data = webfetch.read_web_page_chunk('https://example.com/article', offset=0, max_chars=200)
        assert data['title'] == '测试文章标题'
        assert '<webpage_text>' in data['content'] and '</webpage_text>' in data['content']
        assert '阿尔法' in data['content'] and '贝塔' in data['content']
        assert 'alert(1)' not in data['content'] and '导航菜单广告' not in data['content']
        out, _ = execute_agent_tool(1, 'fetch_url', {'url': 'https://example.com/article'})
        assert json.loads(out)['ok']


class TestDynamicToolSubset:
    def test_tool_specs_for_turn_reduces_and_expands(self):
        base_names = {s['function']['name'] for s in tool_specs_for_turn(1, '嗯嗯', mode='chat')}
        assert 'search_records' in base_names and 'schedule_reminder' not in base_names
        rem_names = {s['function']['name'] for s in tool_specs_for_turn(1, '每天晚上10点提醒我睡觉', mode='chat')}
        assert 'schedule_reminder' in rem_names
        pub_names = {s['function']['name'] for s in tool_specs_for_turn(1, '帮我把这篇草稿发布并整理标签', mode='chat')}
        assert {'prepare_publish', 'organize_document', 'list_tags'}.issubset(pub_names)
