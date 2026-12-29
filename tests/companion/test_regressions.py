"""伴侣与后台队列 P0 修复回归测试：租约、优先级、记忆工具、引用诚实、向量召回与模型兼容。"""

import json
import types
from array import array

from werkzeug.security import generate_password_hash

from backend.models import (
    add_agent_memory,
    create_post,
    create_user,
    get_agent_memory,
    get_companion_settings,
    list_agent_memories,
    update_companion_settings,
)
from backend.models.db import get_db_context
from backend.services import task_queue
from backend.services.task_queue import _claim_next, _finish, enqueue


def _enable(user_id):
    update_companion_settings(user_id, enabled=True)


def _post(user_id, title, body, **kwargs):
    values = {
        'title': title, 'content': body, 'is_published': True,
        'author_id': user_id, 'access_level': 'public',
        'post_type': 'blog', 'type': 'post',
    }
    values.update(kwargs)
    return create_post(**values)


def _make_user(username, role='author'):
    return create_user(
        username=username, password_hash=generate_password_hash('Pass123!', method='pbkdf2:sha256'),
        role=role, display_name=username, bio='',
    )


class TestTaskLeaseAndPriority:

    def test_stale_running_task_reclaimed_and_dedupe_released_after_exhaustion(self, temp_db, monkeypatch):
        monkeypatch.setattr(task_queue, 'LEASE_TIMEOUT_SECONDS', 600)
        task_id = enqueue('companion_profile', {'user_id': 1},
                          dedupe_key='lease:test', max_attempts=2)
        first = _claim_next()
        assert first['id'] == task_id and first['attempts'] == 1
        # 同 key 在 running 期间不可重复入队
        assert enqueue('companion_profile', {'user_id': 1}, dedupe_key='lease:test') is None

        with get_db_context() as conn:
            conn.execute("UPDATE background_tasks SET locked_at='2000-01-01 00:00:00' WHERE id=?", (task_id,))

        reclaimed = _claim_next()
        assert reclaimed and reclaimed['id'] == task_id and reclaimed['attempts'] == 2

        # 模拟第二次执行也崩溃且达到最大重试次数：回收时直接 failed 并释放去重键
        with get_db_context() as conn:
            conn.execute("UPDATE background_tasks SET locked_at='2000-01-01 00:00:00' WHERE id=?", (task_id,))
        assert _claim_next() is None
        with get_db_context() as conn:
            row = conn.execute('SELECT status FROM background_tasks WHERE id=?', (task_id,)).fetchone()
        assert row['status'] == 'failed'
        fresh_id = enqueue('companion_profile', {'user_id': 1}, dedupe_key='lease:test')
        assert fresh_id and fresh_id != task_id
        _finish(_claim_next())

    def test_fresh_running_task_not_reclaimed(self, temp_db):
        enqueue('companion_memory_reflect', {'user_id': 1}, dedupe_key='fresh:1')
        claimed = _claim_next()
        assert claimed['status'] == 'running'
        assert _claim_next() is None

    def test_priority_order_and_backfill_yields_to_reflection(self, temp_db):
        low_id = enqueue('companion_backfill_batch', {'run_id': 1}, priority=1)
        high_id = enqueue('companion_memory_reflect', {'user_id': 1}, priority=10)
        normal_id = enqueue('companion_profile', {'user_id': 1}, priority=4)

        picked_ids = []
        for _ in range(3):
            t = _claim_next()
            assert t is not None
            picked_ids.append(t['id'])
            _finish(t)
        assert picked_ids == [high_id, normal_id, low_id]


class TestMemoryToolsAndReflectionDedup:

    def test_four_tools_crud_and_ok_reflects_reality(self, test_user):
        from backend.services.companion.memory import CHAT_MEMORY_TOOL_SPECS
        from backend.services.companion.memory import execute_memory_tool

        assert [t['function']['name'] for t in CHAT_MEMORY_TOOL_SPECS] == [
            'recall_memory', 'save_memory', 'update_memory', 'forget_memory',
        ]
        uid = test_user['id']
        out, rec = execute_memory_tool(uid, 'save_memory', json.dumps({
            'category': 'event', 'content': '用户下周五去上海出差三天', 'salience': 7,
        }))
        assert json.loads(out)['ok'] is True and rec['action'] == 'save'
        mid = json.loads(out)['memory_id']
        assert get_agent_memory(uid, mid)['content'] == '用户下周五去上海出差三天'

        bad_out, bad_rec = execute_memory_tool(uid, 'save_memory', json.dumps({
            'category': 'fact', 'content': '   ',
        }))
        assert json.loads(bad_out)['ok'] is False and bad_rec is None

        up_out, _ = execute_memory_tool(uid, 'update_memory', json.dumps({
            'memory_id': mid, 'content': '用户下周三去上海出差三天',
        }))
        assert json.loads(up_out)['ok'] is True
        assert get_agent_memory(uid, mid)['content'] == '用户下周三去上海出差三天'

        miss_out, _ = execute_memory_tool(uid, 'update_memory', json.dumps({
            'memory_id': 999999, 'content': '不存在',
        }))
        assert json.loads(miss_out)['ok'] is False

        f_out, _ = execute_memory_tool(uid, 'forget_memory', json.dumps({'memory_id': mid}))
        assert json.loads(f_out)['ok'] is True
        again_out, _ = execute_memory_tool(uid, 'forget_memory', json.dumps({'memory_id': mid}))
        assert json.loads(again_out)['ok'] is False

    def test_natural_remember_phrase_via_chat_tool_loop_saves_before_confirming(self, test_user):
        from backend.services.companion.conversation import chat_general

        uid = test_user['id']
        _enable(uid)

        class _RememberToolProvider:
            SUPPORTS_CHAT_TOOLS = True
            SUPPORTS_THINKING_LEVEL = True

            def __init__(self):
                self.calls = 0

            def chat_messages(self, messages, temperature=0.9, max_tokens=900,
                              thinking_level='default', tools=None):
                self.calls += 1
                if self.calls == 1:
                    assert tools and any(t['function']['name'] == 'save_memory' for t in tools)
                    return {
                        'text': '',
                        'tool_calls': [{
                            'id': 'tc1', 'type': 'function',
                            'function': {
                                'name': 'save_memory',
                                'arguments': json.dumps({
                                    'category': 'event', 'content': '用户下周五要去上海出差',
                                }, ensure_ascii=False),
                            },
                        }],
                        'tokens_used': 50,
                    }
                return {'text': '好，记下了，下周五去上海出差。', 'tokens_used': 30}

        provider = _RememberToolProvider()
        # “帮我记一下”不匹配旧的行首“记住”正则，验证走工具同步落库
        result = chat_general(uid, '帮我记一下下周五要去上海出差', mode='chat', provider=provider)
        assert result['explicit_memory'] is None
        contents = [m['content'] for m in list_agent_memories(uid, status='active')]
        assert any('上海出差' in c for c in contents)
        assert result['memory_actions'] and result['memory_actions'][0]['action'] == 'save'

        with get_db_context() as conn:
            row = conn.execute(
                "SELECT payload, priority FROM background_tasks WHERE kind='companion_memory_reflect'"
            ).fetchone()
        assert row is not None and row['priority'] == 10
        payload = json.loads(row['payload'])
        assert payload['prior_tool_actions'][0]['content'] == '用户下周五要去上海出差'

    def test_reflection_receives_prior_tool_actions(self, test_user, monkeypatch):
        captured = {}

        def fake_reflect(user_id, user_message, assistant_reply, recent_context='', candidate_memories=None, provider=None):
            captured['recent_context'] = recent_context
            return {'ops': [], 'inner_note': ''}, {'tokens_used': 0}

        monkeypatch.setattr('backend.services.companion.memory.reflection.reflect_chat_memory', fake_reflect)
        from backend.services.companion.memory import process_memory_reflection

        process_memory_reflection(
            test_user['id'], '帮我记一下下周三去广州', '好，记住了',
            prior_tool_actions=[{'action': 'save', 'content': '用户下周三去广州出差'}],
        )
        assert '用户下周三去广州出差' in captured['recent_context']
        assert '已完成的记忆变更' in captured['recent_context']

    def test_pure_forget_command_skips_background_reflection(self, test_user):
        from backend.services.companion.memory import schedule_memory_reflection

        assert schedule_memory_reflection(test_user['id'], 1, '忘掉我对芒果过敏', '行，不提了') is None


class TestRecallAndCitations:

    def test_irrelevant_high_salience_memory_with_low_cosine_excluded(self, test_user):
        from backend.models import recall_agent_memories

        uid = test_user['id']
        irr_id, _ = add_agent_memory(uid, 'fact', '用户家里养了热带鱼', salience=10)
        rel_id, _ = add_agent_memory(uid, 'fact', '最近半夜经常醒来睡不好', salience=5)
        with get_db_context() as conn:
            conn.execute('UPDATE companion_agent_memories SET embedding=? WHERE id=?',
                         (array('f', [0.0, 1.0]).tobytes(), irr_id))
            conn.execute('UPDATE companion_agent_memories SET embedding=? WHERE id=?',
                         (array('f', [1.0, 0.0]).tobytes(), rel_id))

        hits = recall_agent_memories(uid, '怎么改善失眠', query_vector=[1.0, 0.0], limit=10)
        ids = [m['id'] for m in hits]
        assert rel_id in ids and irr_id not in ids

    def test_query_embedding_cached_within_ttl(self, test_user, monkeypatch):
        from backend.services.companion.memory import retrieval

        retrieval.clear_query_embedding_cache()
        calls = []

        def fake_embed(user_id, text):
            calls.append(text)
            return [1.0, 0.0], 'fake-model'

        monkeypatch.setattr(retrieval, '_embed_memory_text', fake_embed)
        retrieval.recall_relevant_memories(test_user['id'], '相同查询文本')
        retrieval.recall_relevant_memories(test_user['id'], '相同查询文本')
        assert calls == ['相同查询文本']
        retrieval.clear_query_embedding_cache()

    def test_plain_text_citations_only_from_explicit_marker(self):
        from backend.services.companion.llm.understanding.chat import _chat_payload_from_raw

        sections = {'context_post_ids': [11, 12, 13, 14], 'allowed_post_ids': [11, 12, 13, 14]}
        plain = _chat_payload_from_raw('只是随口聊聊，没引用任何记录。', sections)
        assert plain['reply'] == '只是随口聊聊，没引用任何记录。'
        assert plain['used_post_ids'] == []

        cited = _chat_payload_from_raw('你上次提到睡眠变浅。\n[[sources: 13, 99, 13]]', sections)
        assert cited['reply'] == '你上次提到睡眠变浅。'
        assert cited['used_post_ids'] == [13]

        bad_marker = _chat_payload_from_raw('测试 [[sources:]] 空标记', sections)
        assert '[[' not in bad_marker['reply'] and bad_marker['used_post_ids'] == []


class TestEmbeddingAndAuthorScope:

    def test_embeddings_model_isolation_and_clean_text_build(self, test_user):
        from backend.models.embeddings import upsert_embedding, search_similar
        from backend.tasks.embedding_task import _build_text

        uid = test_user['id']
        p1 = _post(uid, 'P1', '<p>正文一</p>')
        p2 = _post(uid, 'P2', '<p>正文二</p>')
        upsert_embedding('post', p1, [1.0, 0.0], model='model-a', content_hash='h1')
        upsert_embedding('post', p2, [0.9, 0.1], model='model-b', content_hash='h2')

        only_a = search_similar([1.0, 0.0], top_k=10, model='model-a')
        assert [pid for _t, pid, _s in only_a] == [p1]
        both = search_similar([1.0, 0.0], top_k=10)
        assert {pid for _t, pid, _s in both} == {p1, p2}

        clean = _build_text('标题', '<p style="color:red">你好&nbsp;世界</p><script>alert(1)</script><style>p{color:blue}</style>')
        assert clean == '标题\n你好 世界'
        assert '<' not in clean and 'color' not in clean

    def test_vector_hit_outside_recent_window_and_other_author_filtered(self, test_user, monkeypatch):
        from backend.services.companion.understanding import evidence as ev

        uid = test_user['id']
        other_uid = _make_user('other_author_p0')
        old_id = _post(uid, '早年旅行记录', '那次去山里住了几天，看了很久的云。')
        other_id = _post(other_uid, '别人公开文章', '别人的生活感悟正文。')
        recent_id = _post(uid, '近期普通记录', '今天普通的一天。')

        recent_row = {'id': recent_id, 'title': '近期普通记录', 'content': '今天普通的一天。', 'created_at': '2026-12-20 10:00:00'}
        monkeypatch.setattr(ev, '_eligible_post_rows', lambda *a, **kw: [recent_row])
        monkeypatch.setattr('backend.ai_services.embeddings.get_embedding_config',
                            lambda _uid: {'enabled': True, 'api_key': 'k', 'model': 'm-test'})
        monkeypatch.setattr('backend.ai_services.embeddings.embed_text', lambda text, cfg: [1.0, 0.0])
        monkeypatch.setattr('backend.models.embeddings.search_similar',
                            lambda *a, **kw: [('post', other_id, 0.99), ('post', old_id, 0.95)])

        _enable(uid)
        settings = get_companion_settings(uid)
        candidates = ev.retrieve_evidence_candidates(uid, ['完全无字面重叠的查询词xyz'], [], settings, limit=5)
        ids = [c['id'] for c in candidates]
        assert old_id in ids
        assert other_id not in ids

    def test_build_companion_scope_scopes_to_author(self, test_user):
        from backend.models import build_companion_scope

        uid = test_user['id']
        other_uid = _make_user('other_author_scope')
        _post(other_uid, '他人文章', '他人内容')
        settings = get_companion_settings(uid)
        conditions, params = build_companion_scope(uid, settings)
        with get_db_context() as conn:
            cnt = conn.execute(
                f"SELECT COUNT(*) FROM posts p WHERE {' AND '.join(conditions)}", params,
            ).fetchone()[0]
        assert cnt == 0

    def test_companion_pages_render_migration_banner_instead_of_500(self, client, test_user, temp_db):

        with client.session_transaction() as sess:
            sess['user_id'] = test_user['id']
            sess['username'] = test_user['username']
            sess['role'] = test_user['role']

        with get_db_context() as conn:
            conn.execute("DELETE FROM schema_migrations WHERE version = '018_companion'")
            conn.execute('DROP TABLE companion_profile')

        page = client.get('/companion')
        assert page.status_code == 200
        assert '数据库迁移尚未执行' in page.get_data(as_text=True)

        admin_page = client.get('/admin/companion')
        assert admin_page.status_code == 200
        assert '数据库迁移尚未执行' in admin_page.get_data(as_text=True)


class TestThinkingAndJsonMode:

    def test_json_mode_option_only_for_supporting_providers(self):
        from backend.services.companion.llm.understanding.common import _json_mode
        from backend.ai_services.dashscope_provider import DashscopeProvider

        real = DashscopeProvider('sk-test-key')
        assert _json_mode(real) == {'response_format': {'type': 'json_object'}}
        assert _json_mode(types.SimpleNamespace()) == {}

    def test_generate_text_json_mode_falls_back_on_400(self, monkeypatch):
        from backend.ai_services.dashscope_provider import DashscopeProvider

        provider = DashscopeProvider('sk-test-key')
        calls = []

        class _FakeError(Exception):
            status_code = 400

        class _Completions:
            def create(self, **kwargs):
                calls.append(kwargs)
                if 'response_format' in kwargs:
                    raise _FakeError('400 response_format not supported')
                msg = types.SimpleNamespace(content='{"ok": true}', reasoning_content=None)
                usage = types.SimpleNamespace(
                    prompt_tokens=10, completion_tokens=5, total_tokens=15,
                    prompt_tokens_details=None, completion_tokens_details=None,
                )
                return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=usage)

        provider.client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=_Completions()))
        res = provider.generate_text(
            'test', response_format={'type': 'json_object'}, thinking_level='off')
        assert res['text'] == '{"ok": true}'
        assert len(calls) == 2
        assert calls[0]['response_format'] == {'type': 'json_object'}
        assert 'response_format' not in calls[1]
        assert calls[1]['extra_body'] == {'enable_thinking': False}
