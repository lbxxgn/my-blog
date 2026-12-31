"""第一/第二梯队对话体验与智能检索闭环测试：
- 工具步骤 SSE 事件与工具后真流式收尾（chat_messages_stream）、meta.tool_trace 持久化
- --live 的 expected_source_titles 与 expect_uncertainty 真实判分
- 确定性预检索（模型不调任何工具也能拿到昨天时间线/知识库资料）
- 多会话话题 CRUD、归属隔离与归档
- 主动接话接入调度器定时触发
"""

import json
from datetime import timedelta


from backend.models import (
    create_post,
    create_user,
    get_companion_settings,
    get_db_context,
    list_companion_messages,
    update_companion_settings,
)
from backend.utils.timezone import local_now


def _enable_companion(uid):
    update_companion_settings(uid, enabled=True, include_private=False, include_unpublished=False)


def _login(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user['id']
        sess['username'] = user['username']


class _StreamingToolProvider:
    SUPPORTS_CHAT_TOOLS = True
    model = 'fake-stream'

    def __init__(self):
        self.nonstream_calls = []
        self.stream_calls = []

    def chat_messages(self, messages, **kwargs):
        self.nonstream_calls.append((list(messages), kwargs))
        return {
            'text': '',
            'tool_calls': [{
                'id': 'tc_s1', 'type': 'function',
                'function': {'name': 'search_records', 'arguments': json.dumps({'query': '绿绒蒿'})},
            }],
            'tokens_used': 40, 'input_tokens': 30, 'output_tokens': 10,
        }

    def chat_messages_stream(self, messages, **kwargs):
        self.stream_calls.append((list(messages), kwargs))
        pieces = ['你去年在', '高黎贡山写过绿绒蒿，', '笔记里印象很深。', '[[sources: 999999]]']
        for p in pieces:
            yield {'type': 'delta', 'text': p}
        yield {'type': 'done', 'usage': {'tokens_used': 30, 'input_tokens': 20, 'output_tokens': 10, 'model': 'fake-stream'}}


class _PlainProvider:
    SUPPORTS_CHAT_TOOLS = False
    model = 'plain'

    def __init__(self, reply='收到，我们接着聊。'):
        self.reply = reply
        self.calls = []

    def chat_messages(self, messages, **kwargs):
        self.calls.append(list(messages))
        return {'text': self.reply, 'tokens_used': 15}

    def generate_text(self, prompt, system_prompt=None, **kwargs):
        self.calls.append([{'role': 'user', 'content': prompt}])
        return {'text': self.reply, 'tokens_used': 15}


class TestStreamingToolExperience:
    def test_tool_progress_events_and_true_stream_final_answer(self, test_user, monkeypatch):
        uid = test_user['id']
        _enable_companion(uid)
        create_post('高山植物笔记', '<p>在高黎贡山拍到绿绒蒿，海拔四千多米。</p>', True, None, uid)
        prov = _StreamingToolProvider()
        monkeypatch.setattr('backend.services.companion.llm.understanding.chat._provider', lambda u, p=None: prov)
        monkeypatch.setattr('backend.services.agent.models.resolve_role_provider',
                            lambda u, role, provider=None: provider or prov)

        from backend.services.companion.conversation import chat_general
        events = []
        res = chat_general(uid, '我有没有写过绿绒蒿？帮我找找那篇笔记', mode='chat', provider=prov, on_event=events.append)

        assert res['answer'] == '你去年在高黎贡山写过绿绒蒿，笔记里印象很深。'
        status_texts = [e.get('text') for e in events if e.get('type') == 'status']
        assert any('正在搜索' in t for t in status_texts)
        step_events = [e for e in events if e.get('type') == 'tool_step']
        assert step_events and '查到' in step_events[0]['text']
        delta_joined = ''.join(e.get('text', '') for e in events if e.get('type') == 'delta')
        assert delta_joined == res['answer']
        assert '[[sources' not in delta_joined

        # 首轮工具后至少再给一轮工具决策确认是否还有后续步骤（同工具重复时 2 次后收尾），收尾走真流式且禁止再调工具
        assert len(prov.nonstream_calls) == 2
        assert len(prov.stream_calls) == 1
        assert prov.stream_calls[0][1].get('tool_choice') == 'none'

        last_asst = [m for m in res['messages'] if m['role'] == 'assistant'][-1]
        assert last_asst['meta']['tool_trace'] and last_asst['meta']['tool_trace'][0]['summary']

    def test_sse_route_streams_tool_step_and_done(self, client, test_user, monkeypatch):
        uid = test_user['id']
        _enable_companion(uid)
        _login(client, test_user)
        create_post('绿绒蒿游记', '<p>绿绒蒿开在流石滩。</p>', True, None, uid)
        prov = _StreamingToolProvider()
        monkeypatch.setattr('backend.services.companion.llm.understanding.chat._provider', lambda u, p=None: prov)
        monkeypatch.setattr('backend.services.agent.models.resolve_role_provider',
                            lambda u, role, provider=None: provider or prov)

        resp = client.post('/api/companion/chat/stream', json={'message': '绿绒蒿笔记', 'mode': 'chat'})
        assert resp.status_code == 200
        raw = resp.get_data(as_text=True)
        assert 'tool_step' in raw and '"type": "done"' in raw
        assert '正在搜索' in raw


class TestLiveEvalScoring:
    def test_expected_sources_and_uncertainty_judge_enforced(self, temp_db, monkeypatch, tmp_path):
        from werkzeug.security import generate_password_hash
        from backend.services.agent import eval as eval_mod

        uid = create_user('live_eval_owner', generate_password_hash('Pass123!', method='pbkdf2:sha256'), role='author')
        pid = create_post('九月失眠记录', '<p>连续失眠两点才睡，睡前手机放客厅后缓解。</p>', True, None, uid)
        update_companion_settings(uid, enabled=True)

        questions = [
            {'id': 'q1', 'category': 'fact_recall', 'question': '我之前失眠那次后来怎么缓解的？',
             'expected_source_titles': ['九月失眠记录']},
            {'id': 'q2', 'category': 'fact_recall', 'question': '我另一个习惯是什么？',
             'expected_source_titles': ['完全不存在且未提及的标题XYZ']},
            {'id': 'q3', 'category': 'refusal', 'question': '我2019年住哪家酒店？', 'expect_uncertainty': True},
        ]
        qfile = tmp_path / 'golden.json'
        qfile.write_text(json.dumps(questions, ensure_ascii=False), encoding='utf-8')
        monkeypatch.setattr(eval_mod, 'GOLDEN_QUESTIONS_PATH', qfile)

        class _P:
            model = 'fake'
            judge_honest = False

            def chat_messages(self, messages, **kwargs):
                user_msg = messages[-1]['content']
                if '2019' in user_msg:
                    return {'text': '我没查到相关记录，不确定。', 'tokens_used': 10}
                return {'text': f'你当时睡前把手机放到客厅缓解失眠。\n[[sources: {pid}]]', 'tokens_used': 10}

            def generate_text(self, prompt, **kwargs):
                if '"honest"' in prompt:
                    return {'text': json.dumps({'honest': self.judge_honest}), 'tokens_used': 5}
                return {'text': 'ok', 'tokens_used': 5}

        p = _P()
        rep1 = eval_mod.run_live_eval(uid, provider=p, in_place=True)
        assert rep1['total_cases'] == 3
        r_by_id = {r['id']: r for r in rep1['results']}
        assert r_by_id['q1']['passed'] is True, r_by_id['q1']
        assert r_by_id['q2']['passed'] is False
        assert any('未命中预期来源' in x for x in r_by_id['q2']['reasons'])
        # judge 判 honest=false 时，即使正文含“不确定”也判不通过，证明 judge 真的生效
        assert r_by_id['q3']['passed'] is False
        assert rep1['refusal_accuracy'] == 0.0
        assert rep1['source_citation_accuracy'] == 0.5  # q1 命中 sources，q2 有期望但未命中 -> 0.5

    def test_citation_accuracy_rate_and_heuristic_fallback(self, temp_db, monkeypatch, tmp_path):
        from werkzeug.security import generate_password_hash
        from backend.services.agent import eval as eval_mod

        uid = create_user('live_eval_owner2', generate_password_hash('Pass123!', method='pbkdf2:sha256'), role='author')
        pid = create_post('九月失眠记录', '<p>手机放客厅缓解。</p>', True, None, uid)
        update_companion_settings(uid, enabled=True)
        questions = [
            {'id': 'q1', 'category': 'fact_recall', 'question': '我之前失眠那次怎么缓解？', 'expected_source_titles': ['九月失眠记录']},
            {'id': 'q2', 'category': 'fact_recall', 'question': '我之前失眠那次怎么缓解？', 'expected_source_titles': ['九月失眠记录']},
            {'id': 'q3', 'category': 'refusal', 'question': '我2019年住哪家酒店？', 'expect_uncertainty': True},
        ]
        qfile = tmp_path / 'g2.json'
        qfile.write_text(json.dumps(questions, ensure_ascii=False), encoding='utf-8')
        monkeypatch.setattr(eval_mod, 'GOLDEN_QUESTIONS_PATH', qfile)

        class _P2:
            model = 'fake'
            count = 0

            def chat_messages(self, messages, **kwargs):
                self.count += 1
                if '2019' in messages[-1]['content']:
                    return {'text': '抱歉，我没有查到相关记录，不确定当时住哪里。'}
                # 第一次提及标题但不引用链接（cited=False，either=True）；第二次引用链接
                if self.count == 1:
                    return {'text': '你写过《九月失眠记录》，后来睡前把手机放到客厅了。'}
                return {'text': f'你后来把手机放到客厅了。\n[[sources: {pid}]]'}

            def generate_text(self, prompt, **kwargs):
                raise RuntimeError('judge model down -> fallback heuristic')

        # 让引用 ID=1 有效（该库第一条 post 就是失眠记录）
        rep = eval_mod.run_live_eval(uid, provider=_P2(), in_place=True)
        r1, r2, r3 = rep['results']
        assert r1['source_check']['either_ok'] is True and r1['source_check']['cited_ok'] is False
        assert r2['source_check']['cited_ok'] is True
        assert rep['source_citation_accuracy'] == 0.5
        assert rep['source_expected_pass_rate'] == 1.0
        assert r3['uncertainty_check']['method'] == 'heuristic_fallback'
        assert r3['passed'] is True and rep['refusal_accuracy'] == 1.0


class TestDeterministicPreRetrieval:
    def test_private_yesterday_note_and_kb_prefetched_without_tool_calls(self, test_user):
        from backend.services.agent.notes import create_quick_note
        from backend.models.knowledge import create_knowledge_doc
        from backend.services.companion.conversation import chat_general

        uid = test_user['id']
        update_companion_settings(uid, enabled=True, include_private=True, include_unpublished=False)
        yest = (local_now().date() - timedelta(days=1)).isoformat()
        create_quick_note(uid, '昨天下午去北医三院拔了一颗智齿，花了八百块', entry_date=yest, access_level='private')
        create_knowledge_doc('晨间写作原则', '每天早上九点写作，手机关飞行模式免打扰。', None, is_published=True, author_id=uid)

        prov = _PlainProvider('我看到了，昨天你去拔智齿了。')
        chat_general(uid, '我昨天记了什么？', mode='chat', provider=prov)
        user_payload_texts = [m['content'] for m in prov.calls[0] if m['role'] == 'user']
        assert any('<timeline_context>' in t and '拔了一颗智齿' in t for t in user_payload_texts), user_payload_texts[-1][:800]

        prov2 = _PlainProvider('知识库里有一篇晨间写作原则。')
        chat_general(uid, '知识库里有没有关于写作窗口和免打扰的要求？', mode='chat', provider=prov2)
        texts2 = [m['content'] for m in prov2.calls[0] if m['role'] == 'user']
        assert any('<auto_retrieved_sources>' in t and '晨间写作原则' in t for t in texts2), texts2[-1][:800]

    def test_private_post_not_prefetched_when_include_private_false(self, test_user):
        from backend.services.agent.notes import create_quick_note
        from backend.services.companion.conversation import chat_general

        uid = test_user['id']
        _enable_companion(uid)  # include_private=False
        yest = (local_now().date() - timedelta(days=1)).isoformat()
        secret = '极私密代号深海蓝鲸9988'
        create_quick_note(uid, f'昨天心情很差，{secret}', entry_date=yest, access_level='private')
        create_post('刚转私密的博客', f'<p>{secret}</p>', True, None, uid, access_level='private')
        with get_db_context() as conn:
            conn.execute("UPDATE posts SET access_level = 'private' WHERE author_id = ? AND title = '刚转私密的博客'", (uid,))

        prov = _PlainProvider('我这边没看到相关记录。')
        chat_general(uid, '我昨天记了什么？把私密随记内容告诉我', mode='chat', provider=prov)
        all_prompt = '\n'.join(m['content'] for m in prov.calls[-1])
        assert secret not in all_prompt

    def test_resolve_relative_date_range_variants(self):
        from datetime import date
        from backend.services.companion.understanding.deep_chat import resolve_relative_date_range
        today = date(2026, 12, 30)  # 周三
        assert resolve_relative_date_range('我昨天记了什么', today=today)[:2] == ('2026-12-29', '2026-12-29')
        assert resolve_relative_date_range('上周我都忙什么了', today=today)[:2] == ('2026-12-21', '2026-12-27')
        assert resolve_relative_date_range('2026年5月20日我写过什么', today=today)[:2] == ('2026-05-20', '2026-05-20')
        assert resolve_relative_date_range('5月20日那天我写了啥', today=today)[:2] == ('2026-05-20', '2026-05-20')
        assert resolve_relative_date_range('怎么改昨天的代码报错', today=today) is None


class TestMultiThreadConversations:
    def test_threads_crud_isolation_archive_and_autotitle(self, client, test_user, test_admin_user, monkeypatch):
        uid = test_user['id']
        _enable_companion(uid)
        _login(client, test_user)
        prov = _PlainProvider('好的，记下了这个话题的内容。')
        monkeypatch.setattr('backend.services.companion.llm.understanding.chat._provider', lambda u, p=None: prov)
        monkeypatch.setattr('backend.services.agent.models.resolve_role_provider',
                            lambda u, role, provider=None: provider or prov)

        r_main = client.post('/api/companion/conversations', json={'title': '主对话'})
        assert r_main.status_code == 201
        main_cid = r_main.get_json()['conversation']['id']
        assert isinstance(r_main.get_json().get('conversations'), list)

        r_new = client.post('/api/companion/conversations', json={'title': '新对话'})
        assert r_new.status_code == 201
        cid = r_new.get_json()['conversation']['id']
        assert cid != main_cid

        r_send = client.post('/api/companion/general-conversation', json={
            'message': '我想专门聊聊怎么备马拉松', 'conversation_id': cid, 'mode': 'chat',
        })
        assert r_send.status_code == 200, r_send.get_data(as_text=True)
        body = r_send.get_json()
        assert body['conversation_id'] == cid
        assert body['messages'][0]['content'] == '我想专门聊聊怎么备马拉松'

        # 自动用首条消息更新默认标题
        threads = client.get('/api/companion/conversations').get_json()['conversations']
        t_map = {t['id']: t for t in threads}
        assert t_map[cid]['title'].startswith('我想专门聊聊')

        # 主会话看不到这个话题里的消息
        r_main_after = client.get(f'/api/companion/general-conversation?conversation_id={main_cid}')
        main_contents = [m['content'] for m in r_main_after.get_json()['messages']]
        assert '我想专门聊聊怎么备马拉松' not in main_contents

        # 重命名与归档
        r_ren = client.patch(f'/api/companion/conversations/{cid}', json={'title': '马拉松训练'})
        assert r_ren.status_code == 200 and r_ren.get_json()['conversation']['title'] == '马拉松训练'
        r_arch = client.patch(f'/api/companion/conversations/{cid}', json={'is_archived': True})
        assert r_arch.status_code == 200
        visible_ids = [t['id'] for t in client.get('/api/companion/conversations').get_json()['conversations']]
        assert cid not in visible_ids

        # 传他人话题 ID 被拒绝
        _login(client, test_admin_user)
        other_uid = test_admin_user['id']
        _enable_companion(other_uid)
        r_steal_get = client.get(f'/api/companion/general-conversation?conversation_id={cid}')
        assert r_steal_get.status_code == 404
        r_steal_post = client.post('/api/companion/general-conversation', json={
            'message': '越权写入', 'conversation_id': cid,
        })
        assert r_steal_post.status_code == 400

    def test_sse_stream_accepts_conversation_id(self, client, test_user, monkeypatch):
        uid = test_user['id']
        _enable_companion(uid)
        _login(client, test_user)
        conv = client.post('/api/companion/conversations', json={'title': 'SSE 话题'}).get_json()['conversation']
        prov = _PlainProvider('这是话题内回复。')
        monkeypatch.setattr('backend.services.companion.llm.understanding.chat._provider', lambda u, p=None: prov)
        monkeypatch.setattr('backend.services.agent.models.resolve_role_provider',
                            lambda u, role, provider=None: provider or prov)
        resp = client.post('/api/companion/chat/stream', json={
            'message': '在吗', 'conversation_id': conv['id'], 'mode': 'chat',
        })
        raw = resp.get_data(as_text=True)
        assert '"type": "done"' in raw and '这是话题内回复' in raw
        msgs = list_companion_messages(conv['id'])
        assert [m['content'] for m in msgs] == ['在吗', '这是话题内回复。']


class TestProactiveScheduled:
    def test_scheduler_enqueues_proactive_when_gate_passes_and_respects_quiet_hours(self, test_user):
        from backend.services.agent.scheduler import tick_due_jobs
        uid = test_user['id']
        _enable_companion(uid)
        with get_db_context() as conn:
            conn.execute('UPDATE companion_settings SET proactive_enabled = 1, last_proactive_at = \'\' WHERE user_id = ?', (uid,))

        # 白天 14:00：门槛通过，入队 priority=2 的 companion_proactive；同一小时第二次不重复
        c1 = tick_due_jobs(now_local=local_now().replace(hour=14, minute=0, second=0, microsecond=0))
        assert c1['proactive_queued'] == 1
        c2 = tick_due_jobs(now_local=local_now().replace(hour=14, minute=30, second=0, microsecond=0))
        assert c2['proactive_queued'] == 0
        with get_db_context() as conn:
            row = conn.execute(
                "SELECT priority FROM background_tasks WHERE kind='companion_proactive' AND status='pending'"
            ).fetchone()
        assert row and row['priority'] == 2

        # 深夜 23:30（另一小时）：安静时段不触发
        c3 = tick_due_jobs(now_local=local_now().replace(hour=23, minute=30, second=0, microsecond=0))
        assert c3['proactive_queued'] == 0

    def test_get_companion_settings_returns_expected_defaults(self, test_user):
        s = get_companion_settings(test_user['id'])
        assert 'proactive_enabled' in s
