"""P1/P2 个人智能体平台集成测试：检索网关、统一工具、快照路由、SSE、语音、调度推送、MCP、评测。"""

import io
import json
import os
from pathlib import Path
import subprocess
import sys


from backend.models import (
    create_post,
    create_user,
    get_companion_settings,
    list_agent_memories,
    list_companion_messages,
    update_companion_settings,
)
from backend.models.agent_platform import (
    add_agent_reminder,
    get_agent_reminder,
    update_agent_preferences,
)
from backend.models.db import get_db_context
from backend.services.agent.search import get_full_document, get_timeline, search_records
from backend.services.agent.tools import execute_agent_tool

ROOT = next(p for p in Path(__file__).resolve().parents if (p / 'pyproject.toml').is_file())


def _enable(user_id, **kw):
    vals = {'enabled': True, 'include_private': False, 'include_unpublished': False}
    vals.update(kw)
    return update_companion_settings(user_id, **vals)


def _post(uid, title, body, **kw):
    vals = {'is_published': True, 'author_id': uid, 'access_level': 'public', 'post_type': 'blog', 'type': 'post'}
    vals.update(kw)
    return create_post(title, body, vals['is_published'], None, vals['author_id'],
                       access_level=vals['access_level'], post_type=vals['post_type'], content_format=vals.get('content_format', 'html'))


def _login(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user['id']
        sess['username'] = user['username']
        sess['role'] = user.get('role', 'author')


def _out(uid, name, args, **kw):
    out, rec = execute_agent_tool(uid, name, args, **kw)
    return json.loads(out), rec


class TestSearchGatewayAndTriggers:

    def test_triggers_sync_direct_sql_and_hybrid_search_across_sources(self, test_user):
        uid = test_user['id']
        _enable(uid)
        pid = _post(uid, '烘焙记录', '<p>周末在家烤了 sourdough 酸面包，用了天然酵种。</p>')
        doc_id = _post(uid, '烘焙知识手册', '酸面包需要提前一晚喂养酵种，控制发酵温度在二十六度。',
                       post_type='knowledge', content_format='markdown')
        j_data, _ = _out(uid, 'create_journal', {'content': '今天在厨房第一次做出带耳朵的乡村面包。'})
        eid = j_data['entry_id']

        # 触发器直接同步：直接 SQL UPDATE 后 FTS 也能搜到新词，无需手动调用同步
        with get_db_context() as conn:
            conn.execute('UPDATE posts SET title = ? WHERE id = ?', ('迷迭香乡村面包', pid))

        r_post = search_records(uid, '酸面包 酵种', scopes=['blog'], limit=5)
        assert any(i['id'] == pid and i['source_type'] == 'blog' for i in r_post)
        r_doc = search_records(uid, '发酵温度 二十六度', scopes=['knowledge'], limit=5)
        assert any(i['id'] == doc_id and i['source_type'] == 'knowledge' for i in r_doc)
        r_j = search_records(uid, '厨房 乡村面包 耳朵', scopes=['journal'], limit=5, include_private_notes=True)
        assert any(i['source_type'] in ('journal', 'note') and i['id'] == eid for i in r_j)
        r_only_blog = search_records(uid, '乡村面包', scopes=['blog'], limit=5)
        assert all(i['source_type'] in ('blog', 'note') for i in r_only_blog)

        # 删除后 FTS 触发器同步清除
        with get_db_context() as conn:
            conn.execute('DELETE FROM posts WHERE id = ?', (pid,))
        r_after = search_records(uid, '酸面包', scopes=['blog'], limit=5)
        assert all(i['id'] != pid for i in r_after)

    def test_permissions_timeline_and_paginated_full_doc(self, test_user):
        from werkzeug.security import generate_password_hash
        other_uid = create_user(username='other_u_search', password_hash=generate_password_hash('x'),
                                role='author', display_name='o')
        uid = test_user['id']
        _enable(uid)
        other_secret = _post(other_uid, '他人密码文章', '<p>机密香草冰淇淋配方暗号。</p>', access_level='password')
        _post(uid, '自己的私密日记', '<p>一段秘密心事</p>', access_level='private')

        # 他人密码文章不能被搜出正文或读出全文
        hits = search_records(uid, '香草冰淇淋 暗号', scopes=['blog'], limit=5)
        assert all(i['id'] != other_secret for i in hits)
        assert get_full_document(uid, 'blog', other_secret) is None
        doc_other = get_full_document(uid, 'blog', _post(other_uid, '他人私密', '<p>绝密</p>', access_level='private'))
        assert doc_other is None

        # 长文分页
        long_body = ''.join(f'第{i}段内容关于摄影光线。' for i in range(500))
        long_id = _post(uid, '长摄影笔记', long_body)
        page1 = get_full_document(uid, 'blog', long_id, offset=0, max_chars=1000)
        assert page1 and page1['has_more'] is True and len(page1['content']) == 1000
        page2 = get_full_document(uid, 'blog', long_id, offset=page1['offset'] + 1000, max_chars=1000)
        assert page2 and page2['content'] != page1['content']

        # 时间线日期过滤
        j_old, _ = __import__('backend.models.agent_platform', fromlist=['add_journal_entry']).add_journal_entry(
            uid, '四月去郊外看油菜花。', entry_date='2026-04-05')
        tl = get_timeline(uid, '2026-04-01', '2026-04-10')
        assert any(it['id'] == j_old for it in tl)
        tl_other = get_timeline(uid, '2026-06-01', '2026-06-10')
        assert all(it['id'] != j_old for it in tl_other)

    def test_tool_group_and_whitelist_guards(self, test_user):
        uid = test_user['id']
        from backend.services.agent.tools import TOOL_GROUP_READ

        out, _ = _out(uid, 'save_memory', {'category': 'fact', 'content': '测试记忆'},
                      allowed_groups=(TOOL_GROUP_READ,))
        assert out['ok'] is False
        out2, _ = _out(uid, 'search_records', {'query': 'x'}, allowed_tool_names={'list_goals'})
        assert out2['ok'] is False


class TestAgentActionsAndChatTools:

    def test_goal_proposal_confirm_and_progress_via_http_and_tool(self, client, test_user):
        _login(client, test_user)
        uid = test_user['id']
        gdata, _ = _out(uid, 'propose_goal', {'title': '每周写一篇长文', 'horizon': 'month'})
        assert gdata['ok'] and gdata['status'] == 'proposed'
        gid = gdata['goal_id']

        r = client.post(f'/api/agent/goals/{gid}/confirm', json={'approve': True})
        assert r.status_code == 200 and r.get_json()['goal']['status'] == 'active'

        r2 = client.patch(f'/api/agent/goals/{gid}', json={'note': '本周已写完一篇草稿', 'target_value': 4, 'current_value': 1})
        assert r2.status_code == 200 and r2.get_json()['goal']['current_value'] == 1

        p_out, _ = _out(uid, 'update_goal_progress', {'goal_title': '写一篇长文', 'progress_note': '又写了一篇', 'delta': 1})
        assert p_out['ok'] and p_out['goal']['current_value'] == 2

    def test_draft_created_unpublished_via_tool(self, test_user):
        d_out, _ = _out(test_user['id'], 'create_draft', {
            'title': '一次未发布的复盘草稿', 'content': '## 核心想法\n保留事实。', 'target': 'post',
        })
        assert d_out['ok'] and d_out['is_published'] is False and d_out['url'] == f"/admin/edit/{d_out['draft_id']}"
        with get_db_context() as conn:
            row = conn.execute('SELECT is_published, access_level, post_type FROM posts WHERE id=?', (d_out['draft_id'],)).fetchone()
        assert row['is_published'] == 0 and row['access_level'] == 'private'

    def test_chat_general_uses_unified_tools_and_passes_journal_to_reflection(self, test_user, monkeypatch):
        from backend.services.companion.conversation import chat_general

        uid = test_user['id']
        _enable(uid)
        _post(uid, '高山植物笔记', '<p>去年在高黎贡山拍到了绿绒蒿，非常震撼。</p>')

        class _AgentLoopProvider:
            SUPPORTS_CHAT_TOOLS = True
            SUPPORTS_THINKING_LEVEL = True

            def __init__(self):
                self.round = 0
                self.seen_tool_results = []

            def chat_messages(self, messages, temperature=0.9, max_tokens=900, thinking_level='default', tools=None):
                self.round += 1
                if self.round == 1:
                    return {
                        'text': '',
                        'tool_calls': [{
                            'id': 'c1', 'type': 'function',
                            'function': {'name': 'search_records', 'arguments': json.dumps({'query': '绿绒蒿 高山植物', 'scope': 'blog'})},
                        }],
                        'tokens_used': 40,
                    }
                tool_msgs = [m for m in messages if m.get('role') == 'tool']
                self.seen_tool_results.append(tool_msgs[-1]['content'])
                return {'text': '你去年在高黎贡山拍到过绿绒蒿。', 'tokens_used': 30}

        prov = _AgentLoopProvider()
        res = chat_general(uid, '我有没有写过绿绒蒿相关的东西？帮我找找', mode='chat', provider=prov)
        assert '绿绒蒿' in res['answer'] and prov.round == 2
        assert '高山植物笔记' in prov.seen_tool_results[-1]

        # 聊天内 create_journal 工具落库并传给后台反思做去重
        class _JournalToolProvider:
            SUPPORTS_CHAT_TOOLS = True

            def __init__(self):
                self.round = 0

            def chat_messages(self, messages, **kwargs):
                self.round += 1
                if self.round == 1:
                    return {
                        'text': '',
                        'tool_calls': [{
                            'id': 'c2', 'type': 'function',
                            'function': {'name': 'create_journal', 'arguments': json.dumps({'content': '今天傍晚散步看到晚霞特别好看。'})},
                        }],
                        'tokens_used': 20,
                    }
                return {'text': '记下了，今晚的晚霞。', 'tokens_used': 20}

        res2 = chat_general(uid, '记录一下今天傍晚散步看到晚霞特别好看', mode='chat', provider=_JournalToolProvider())
        assert any(a.get('action') == 'journal' for a in res2['tool_actions'])
        from backend.services.agent.notes import list_unified_notes
        entries = list_unified_notes(uid, limit=20)
        assert any('晚霞' in e['clean_text'] for e in entries)
        with get_db_context() as conn:
            row = conn.execute("SELECT payload FROM background_tasks WHERE kind='companion_memory_reflect' ORDER BY id DESC LIMIT 1").fetchone()
        assert row is not None and '晚霞' in row['payload']

    def test_context_slimming_and_shared_snapshot_and_routing(self, test_user):
        from backend.services.companion.understanding.deep_chat import build_deep_chat_sections
        from backend.services.companion.profile import profile_payload
        from backend.services.agent.models import target_model_for_role, resolve_role_provider

        uid = test_user['id']
        update_companion_settings(uid, enabled=True, preferred_name='阿迟', about_user='独立开发者，喜欢安静',
                                  fast_model='qwen-flash-test', reason_model='deepseek-v4-pro')
        snap_sec = build_deep_chat_sections(
            uid, '今天聊点什么好', 'chat', get_companion_settings(uid), None)
        assert '<current_local_time>' in snap_sec['text']
        assert snap_sec['profile_snapshot'] and '阿迟' in snap_sec['about_user']
        assert profile_payload(uid)['snapshot_text'] == snap_sec['profile_snapshot']

        assert target_model_for_role(uid, 'fast') == 'qwen-flash-test'
        assert target_model_for_role(uid, 'reason') == 'deepseek-v4-pro'
        sentinel = object()
        assert resolve_role_provider(uid, 'fast', provider=sentinel) is sentinel

        # 同步生成消息里不再混入硬编码 Python 去重假历史
        captured = {}

        class _CaptureProvider:
            def chat_messages(self, messages, **kwargs):
                captured['messages'] = messages
                return {'text': '好呀，随便聊聊。', 'tokens_used': 10, 'model': 'fake'}

        from backend.services.companion.llm.understanding.chat import generate_deep_chat_response
        generate_deep_chat_response(uid, {'current_message': '你好', 'text': '<interaction_rules>x</interaction_rules>'}, provider=_CaptureProvider())
        flat = json.dumps(captured['messages'], ensure_ascii=False)
        assert 'list(dict.fromkeys' not in flat and '开始写作' not in flat


class TestSSEStreaming:

    def test_sse_streams_deltas_without_leaking_marker_and_persists(self, client, test_user, monkeypatch):
        uid = test_user['id']
        _enable(uid)
        _login(client, test_user)

        class _StreamProvider:
            SUPPORTS_CHAT_TOOLS = False

            def chat_messages(self, messages, **kwargs):
                return {'text': '备用回复', 'tokens_used': 5, 'model': 's'}

            def chat_messages_stream(self, messages, temperature=0.9, max_tokens=2000, thinking_level='default', tools=None):
                for piece in ('最近睡得还好吗？', '[[sources:', ' 999]]'):
                    yield {'type': 'delta', 'text': piece}
                yield {'type': 'done', 'usage': {'input_tokens': 12, 'output_tokens': 8, 'tokens_used': 20, 'model': 'fake-s', 'cost': 0.001}}

        monkeypatch.setattr('backend.services.companion.llm.create_companion_provider', lambda u, **kw: _StreamProvider())
        resp = client.post('/api/companion/chat/stream', json={'message': '今天有点累，想随便聊聊', 'mode': 'chat'})
        assert resp.status_code == 200
        assert 'text/event-stream' in resp.headers.get('Content-Type', '')
        raw = resp.get_data(as_text=True)
        deltas = []
        done = None
        for line in raw.splitlines():
            if line.startswith('data:'):
                ev = json.loads(line[5:].strip())
                if ev['type'] == 'delta':
                    deltas.append(ev['text'])
                elif ev['type'] == 'done':
                    done = ev['result']
        joined = ''.join(deltas)
        assert joined == '最近睡得还好吗？'
        assert '[[' not in joined and done is not None and done['answer'] == '最近睡得还好吗？'
        msgs = list_companion_messages(done['conversation_id'], limit=10)
        assert len(msgs) >= 2 and msgs[-1]['role'] == 'assistant'

        with get_db_context() as conn:
            run_row = conn.execute("SELECT status FROM agent_runs WHERE run_type='chat' ORDER BY id DESC LIMIT 1").fetchone()
        assert run_row and run_row['status'] == 'ok'

    def test_sse_rejects_unauthenticated_or_disabled_before_stream(self, client, test_user):
        r1 = client.post('/api/companion/chat/stream', json={'message': 'hi'})
        assert r1.status_code == 401
        _login(client, test_user)
        r2 = client.post('/api/companion/chat/stream', json={'message': 'hi', 'mode': 'invalid'})
        assert r2.status_code == 400


class TestVoiceJournalAndApiKey:

    def test_voice_upload_stores_raw_and_clean_and_serves_audio_privately(self, client, test_user, tmp_path, monkeypatch):
        monkeypatch.setattr('backend.routes.agent._audio_dir', lambda: tmp_path)
        monkeypatch.setattr('backend.ai_services.asr.transcribe_audio',
                            lambda path, user_id=None, config=None: '嗯那个今天下午我去医院复查了医生说恢复得不错')
        monkeypatch.setattr('backend.ai_services.asr.structure_journal_transcript',
                            lambda uid, raw, provider=None: ({'clean_text': '今天下午我去医院复查了，医生说恢复得不错。', 'mood': '安心', 'energy': 4, 'tags': ['健康']}, {}))
        _login(client, test_user)
        resp = client.post('/api/agent/voice', data={'audio': (io.BytesIO(b'fake-webm-bytes'), 'note.webm'), 'kind': 'moment'},
                           content_type='multipart/form-data')
        assert resp.status_code == 201, resp.get_data(as_text=True)
        data = resp.get_json()
        entry = data['entry']
        assert data['raw_text'] == '嗯那个今天下午我去医院复查了医生说恢复得不错'
        assert entry['clean_text'].startswith('今天下午我去医院')
        assert entry['has_audio'] is True and entry['source'] == 'voice'

        audio_resp = client.get(entry['audio_url'])
        assert audio_resp.status_code == 200 and audio_resp.data == b'fake-webm-bytes'

        # 未登录用户无法下载私密语音
        with client.session_transaction() as sess:
            sess.clear()
        anon_audio = client.get(entry['audio_url'])
        assert anon_audio.status_code == 401

    def test_voice_asr_failure_returns_502_without_journal_row(self, client, test_user, tmp_path, monkeypatch):
        monkeypatch.setattr('backend.routes.agent._audio_dir', lambda: tmp_path)
        def _boom(*a, **kw):
            raise RuntimeError('ASR service timeout')
        monkeypatch.setattr('backend.ai_services.asr.transcribe_audio', _boom)
        _login(client, test_user)
        from backend.services.agent.notes import list_unified_notes
        before = len(list_unified_notes(test_user['id'], limit=50))
        resp = client.post('/api/agent/voice', data={'audio': (io.BytesIO(b'bad'), 'bad.webm')},
                           content_type='multipart/form-data')
        assert resp.status_code == 502 and '语音识别失败' in resp.get_json()['error']
        assert len(list_unified_notes(test_user['id'], limit=50)) == before

    def test_api_key_can_write_journal_without_session(self, client, test_user):
        from backend.models.users import generate_api_key
        key = generate_api_key(test_user['id'])
        resp = client.post('/api/agent/journal', json={'content': '通过快捷指令 API Key 写入的一句记录。'},
                           headers={'X-API-Key': key})
        assert resp.status_code in (200, 201) and resp.get_json()['success'] is True
        from backend.services.agent.notes import list_unified_notes
        assert any('快捷指令' in e['clean_text'] for e in list_unified_notes(test_user['id'], limit=10))

        bad = client.post('/api/agent/journal', json={'content': 'x'}, headers={'X-API-Key': 'invalid-key'})
        assert bad.status_code == 401


class TestSchedulerBriefingsAndPush:

    def test_due_reminder_queued_and_dispatched_once(self, app_with_aliases, test_user, monkeypatch):
        uid = test_user['id']
        past_local = __import__('backend.utils.timezone', fromlist=['local_now']).local_now().strftime('%Y-%m-%d %H:%M')
        rid, _ = add_agent_reminder(uid, '起来喝口水', past_local)
        from backend.services.agent.scheduler import tick_due_jobs
        from backend.services.task_queue import run_pending_tasks

        counts1 = tick_due_jobs()
        assert counts1['reminders_queued'] == 1
        counts2 = tick_due_jobs()
        assert counts2['reminders_queued'] == 0  # 已进入 sending，不会重复领取

        monkeypatch.setattr('backend.services.agent.notify.send_user_notification',
                            lambda *a, **kw: {'sent': True, 'provider': 'webhook'})
        run_pending_tasks(app_with_aliases)
        rem = get_agent_reminder(rid)
        assert rem['status'] == 'sent' and rem['sent_at']
        with get_db_context() as conn:
            rows = conn.execute("SELECT COUNT(*) AS c FROM companion_messages WHERE kind='proactive'").fetchone()
        assert rows['c'] == 1

    def test_morning_and_evening_briefings_offline_templates_and_llm_path(self, test_user, monkeypatch):
        from backend.services.agent.briefings import generate_agent_briefing

        uid = test_user['id']
        # 空数据时 morning/evening 不调用 LLM 直接产出温和模板
        m = generate_agent_briefing(uid, 'morning', push=False, save_to_chat=True)
        assert m['success'] and m['content'] and m['model'] == '(template)'
        e = generate_agent_briefing(uid, 'evening', push=False, save_to_chat=False)
        assert '3.' in e['content'] and e['model'] == '(template)'

        # 有记录时 evening 走模型并记录审计与推送调用
        from backend.models.agent_platform import add_journal_entry
        add_journal_entry(uid, '今天把拖了两周的报告写完了，下午去游了一公里泳。')
        calls = {'push': []}

        class _BriefProvider:
            def generate_text(self, prompt, system_prompt=None, temperature=0.5, max_tokens=700, **kw):
                return {'text': '今天你把拖了两周的报告写完还去游了一公里泳，状态在往上走。晚上早点歇着。', 'tokens_used': 100, 'model': 'fake-chat', 'cost': 0.01}

        monkeypatch.setattr('backend.services.agent.briefings.send_user_notification',
                            lambda user_id, title, text, url='': {'sent': True, 'provider': 'webhook'})
        res = generate_agent_briefing(uid, 'evening', provider=_BriefProvider(), push=True, save_to_chat=True)
        assert '游泳' in res['content'] or '报告' in res['content']
        assert res['push']['sent'] is True

        from backend.models.agent_platform import list_agent_runs
        runs = list_agent_runs(uid, limit=10)
        assert any(r['run_type'] == 'briefing_evening' for r in runs)

    def test_briefing_empty_first_response_retries_without_thinking(self):
        from backend.services.agent.briefings import _call_text_briefing
        from backend.services.agent.models import ROLE_CHAT, ROLE_REASON

        class _FlakyProvider:
            SUPPORTS_THINKING_LEVEL = True

            def __init__(self):
                self.calls = []

            def generate_text(self, prompt, system_prompt=None, temperature=0.5, max_tokens=900, **kw):
                self.calls.append({'max_tokens': max_tokens, **kw})
                if len(self.calls) == 1:
                    return {'text': '', 'model': 'fake-think'}
                return {'text': '  重试后的简报正文  ', 'model': 'fake-think'}

        p_chat = _FlakyProvider()
        text, _usage, _ms = _call_text_briefing(1, ROLE_CHAT, 'p', 's', max_tokens=600, provider=p_chat)
        assert text == '重试后的简报正文'
        assert p_chat.calls[0]['thinking_level'] == 'low'
        assert p_chat.calls[1]['thinking_level'] == 'off' and p_chat.calls[1]['max_tokens'] > 600

        p_reason = _FlakyProvider()
        _call_text_briefing(1, ROLE_REASON, 'p', 's', max_tokens=2400, provider=p_reason)
        assert p_reason.calls[0]['thinking_level'] == 'low'
        assert p_reason.calls[1]['thinking_level'] == 'off' and p_reason.calls[1]['max_tokens'] > 2400

    def test_briefing_persistent_empty_response_raises_after_single_retry(self):
        import pytest
        from backend.services.agent.briefings import _call_text_briefing

        class _EmptyProvider:
            def __init__(self):
                self.calls = []

            def generate_text(self, prompt, system_prompt=None, temperature=0.5, max_tokens=900, **kw):
                self.calls.append(kw)
                return {'text': '   '}

        p = _EmptyProvider()
        with pytest.raises(ValueError, match='模型未返回简报内容'):
            _call_text_briefing(1, 'chat', 'p', 's', provider=p)
        assert len(p.calls) == 2 and all('thinking_level' not in c for c in p.calls)

    def test_scheduled_briefing_slot_claimed_once_per_day(self, test_user, monkeypatch):
        uid = test_user['id']
        update_companion_settings(uid, enabled=True)
        update_agent_preferences(uid, morning_briefing_enabled=True, morning_briefing_time='07:30')
        from backend.services.agent.scheduler import tick_due_jobs
        from datetime import datetime
        fake_local = datetime.strptime(f'{__import__("backend.utils.timezone", fromlist=["local_now"]).local_now().strftime("%Y-%m-%d")} 08:15', '%Y-%m-%d %H:%M')
        r1 = tick_due_jobs(now_local=fake_local)
        r2 = tick_due_jobs(now_local=fake_local)
        assert r1['briefings_queued'] == 1 and r2['briefings_queued'] == 0

    def test_push_channels_payloads_and_test_endpoint(self, client, test_user, monkeypatch):
        from backend.services.agent import notify

        posted = []
        monkeypatch.setattr(notify, 'validate_ai_base_url', lambda url, **kw: url)

        def fake_post(url, body, headers):
            posted.append((url, body, headers))
            return 200, '{"ok":true,"code":0}', {'ok': True, 'code': 0}

        monkeypatch.setattr(notify, '_http_post', fake_post)
        uid = test_user['id']
        update_agent_preferences(uid, notify_provider='serverchan', notify_webhook_url='SCTTESTKEY123')
        r1 = notify.send_user_notification(uid, '标题', '正文')
        assert r1['sent'] is True and posted[-1][0] == 'https://sctapi.ftqq.com/SCTTESTKEY123.send'

        update_agent_preferences(uid, notify_provider='telegram', notify_webhook_url='12345:ABCdefGHIJKL', notify_telegram_chat_id='777')
        r2 = notify.send_user_notification(uid, '标题', '正文')
        assert r2['sent'] is True and posted[-1][0] == 'https://api.telegram.org/bot12345:ABCdefGHIJKL/sendMessage'

        update_agent_preferences(uid, notify_provider='webhook', notify_webhook_url='https://example.com/hook')
        r3 = notify.send_user_notification(uid, '标题', '正文')
        assert r3['sent'] is True

        _login(client, test_user)
        resp = client.post('/api/agent/push-test', json={})
        assert resp.get_json()['sent'] is True


class TestMcpAndEvalAndEditor:

    def test_mcp_protocol_in_process_and_subprocess_read_only(self, temp_db, test_user):
        import importlib.util
        spec = importlib.util.spec_from_file_location('mcp_server_mod', ROOT / 'scripts' / 'mcp_server.py')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        uid = test_user['id']
        pid = _post(uid, '冥想呼吸练习', '<p>每天睡前做十分钟腹式呼吸练习对入睡有帮助。</p>')
        catalog = mod._build_tool_catalog(('read', 'memory', 'write', 'propose'), None)
        assert all('inputSchema' in t for t in catalog)

        init_resp = mod.handle_message({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2024-11-05'}}, uid, (), None, catalog)
        assert init_resp['result']['serverInfo']['name'] == 'my-blog-personal-agent'

        # 真实子进程 stdio 往返（read-only 模式）
        from backend.services.agent.tools import TOOL_REGISTRY, TOOL_GROUP_READ
        ro_names = {n for n, e in TOOL_REGISTRY.items() if e['group'] == TOOL_GROUP_READ} | {'recall_memory'}
        ro_catalog = mod._build_tool_catalog(('read', 'memory', 'write', 'propose'), ro_names)
        ro_names_set = {t['name'] for t in ro_catalog}
        assert 'save_memory' not in ro_names_set and 'search_records' in ro_names_set

        env = dict(os.environ)
        env.update({'DATABASE_URL': f'sqlite:///{temp_db}', 'TESTING': '1',
                    'BACKGROUND_WORKERS_DISABLED': '1', 'PYTHONPATH': str(ROOT)})
        messages = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2024-11-05'}},
            {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
            {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'search_records', 'arguments': {'query': '腹式呼吸 入睡', 'scope': 'blog'}}},
            {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': 'save_memory', 'arguments': {'category': 'fact', 'content': '越权尝试'}}},
        ]
        proc = subprocess.run(
            [sys.executable, str(ROOT / 'scripts' / 'mcp_server.py'), '--user-id', str(uid), '--read-only'],
            input='\n'.join(json.dumps(m, ensure_ascii=False) for m in messages) + '\n',
            capture_output=True, text=True, timeout=60, env=env, cwd=str(ROOT),
        )
        assert proc.returncode == 0, proc.stderr[-500:]
        lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        assert [l['id'] for l in lines] == [1, 2, 3, 4]
        assert lines[2]['result']['content'][0]['text'] and lines[2]['result']['isError'] is False
        results_list = lines[2]['result']['structuredContent'].get('results', [])
        assert any(item['id'] == pid for item in results_list)
        assert lines[3]['result']['isError'] is True  # read-only 拒绝写工具
        assert list_agent_memories(uid, status='active') == []

    def test_offline_eval_baseline_passes_and_golden_file_valid(self):
        from backend.services.agent.eval import run_offline_eval, GOLDEN_QUESTIONS_PATH

        report = run_offline_eval()
        assert report['targets_met'] is True, report['failures']
        assert report['metrics']['security_leak_count'] == 0
        assert report['metrics']['retrieval_recall_at_5'] >= 0.8
        golden = json.loads(GOLDEN_QUESTIONS_PATH.read_text(encoding='utf-8'))
        assert len(golden) >= 30

    def test_editor_ai_uses_clean_long_text_and_author_context(self):
        from backend.ai_services.dashscope_provider import DashscopeProvider
        import types

        captured = []

        class _Comp:
            def create(self, **kwargs):
                captured.append(kwargs['messages'][1]['content'])
                msg = types.SimpleNamespace(content='摘要/续写结果')
                usage = types.SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120)
                return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=usage)

        prov = DashscopeProvider('sk-test')
        prov.client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=_Comp()))
        long_html = '<p>开头部分' + 'x' * 4000 + '中段隐藏细节标记DETAIL</p>' + '<p>结尾部分</p>'
        prov.generate_summary('标题', long_html)
        assert 'DETAIL' in captured[-1] and '<p>' not in captured[-1]

        long_cont = '开头标记' + '<span>普通段落</span>' * 900 + '尾部收尾句'
        prov.continue_writing('标题', long_cont, author_context='<profile_snapshot>喜欢克制文风</profile_snapshot>')
        assert '喜欢克制文风' in captured[-1] and '尾部收尾句' in captured[-1]
