"""伴侣自进化记忆（第二批）：Agentic 工具、混合召回、遗忘墓碑、后台反思与反馈重写闭环。"""

import json
import types


from backend.models import (
    add_agent_memory,
    add_companion_message,
    archive_agent_memory,
    get_agent_memory,
    get_companion_settings,
    is_user_forgotten,
    list_agent_memories,
    list_agent_memory_logs,
    list_companion_messages,
    list_style_examples,
    recall_agent_memories,
    update_agent_memory,
    update_companion_settings,
)
from backend.services.companion.conversation import chat_general
from backend.services.companion.memory import execute_memory_tool
from backend.services.companion.memory import process_memory_reflection
from backend.services.companion.llm.understanding import generate_deep_chat_response


def _enable(user_id):
    update_companion_settings(user_id, enabled=True)


class _PlainProvider:
    """只实现 generate_text 的旧式桩：验证去工具回退与纯文本主对话不回归。"""

    SUPPORTS_THINKING_LEVEL = True

    def __init__(self, replies=None):
        self.replies = list(replies or [])
        self.prompts = []

    def generate_text(self, prompt, system_prompt=None, temperature=0.7, max_tokens=2000, **kwargs):
        self.prompts.append(prompt)
        text = self.replies.pop(0) if self.replies else '行，我记住了。'
        return {
            'text': text, 'tokens_used': 20, 'input_tokens': 15, 'output_tokens': 5,
            'model': 'fake-chat', 'cost': 0.0,
        }


def test_agent_memory_crud_audit_log_and_user_forget_tombstone(test_user):
    uid = test_user['id']
    mid, created = add_agent_memory(uid, 'preference', '不吃香菜，一点都不能放', salience=7, actor='user')
    assert created and mid > 0
    # 相同内容重复写入幂等复用
    mid2, created2 = add_agent_memory(uid, 'preference', '不吃香菜，一点都不能放', salience=5)
    assert mid2 == mid and not created2
    assert get_agent_memory(uid, mid)['salience'] == 7

    updated = update_agent_memory(uid, mid, content='不吃香菜也不吃葱花', pinned=True, actor='user', reason='补充')
    assert updated['pinned'] is True and '葱花' in updated['content']

    # 用户主动忘掉 → 状态归档 + 写入 forget 墓碑
    assert archive_agent_memory(uid, mid, reason='用户说不用记了', actor='user') is True
    assert get_agent_memory(uid, mid)['status'] == 'archived'
    assert is_user_forgotten(uid, '不吃香菜也不吃葱花') is True
    assert '不吃香菜也不吃葱花' not in [m['content'] for m in list_agent_memories(uid, status='active')]
    logs = list_agent_memory_logs(uid)
    assert any(l['action'] == 'forget' for l in logs)
    assert any(l['action'] == 'update' for l in logs)


def test_recall_lexical_pinned_and_vector_similarity(test_user):
    uid = test_user['id']
    add_agent_memory(uid, 'fact', '女儿叫果果，今年五岁', salience=6)
    add_agent_memory(uid, 'preference', '喝咖啡从来不加糖', salience=6, pinned=True)
    add_agent_memory(uid, 'fact', '喜欢纯蓝色窗帘', salience=3)

    recalled = recall_agent_memories(uid, '我女儿果果现在多大了', limit=5)
    contents = [m['content'] for m in recalled]
    assert '女儿叫果果，今年五岁' in contents
    # 置顶记忆即使在非相关问句里也保留
    recalled_other = recall_agent_memories(uid, '顺便问个完全不相关的事xyz', limit=5)
    assert '喝咖啡从来不加糖' in [m['content'] for m in recalled_other]

    # 向量相似度召回（余弦相似度引导同义不同词的查询）
    vec_mid, _ = add_agent_memory(uid, 'fact', '最近睡眠很浅，半夜三点老醒', salience=5)
    add_agent_memory(uid, 'fact', '阳台上种了薄荷和迷迭香', salience=5)
    from array import array
    from backend.models.db import get_db_context
    with get_db_context() as conn:
        conn.execute('UPDATE companion_agent_memories SET embedding = ? WHERE id = ?',
                     (array('f', [1.0, 0.0, 0.0]).tobytes(), vec_mid))
        row = conn.execute('SELECT id FROM companion_agent_memories WHERE user_id = ? AND content LIKE ?',
                           (uid, '阳台%')).fetchone()
        conn.execute('UPDATE companion_agent_memories SET embedding = ? WHERE id = ?',
                     (array('f', [0.0, 1.0, 0.0]).tobytes(), row['id']))
    recalled_vec = recall_agent_memories(uid, '怎么解决睡不着', limit=2, query_vector=[1.0, 0.0, 0.0])
    assert recalled_vec and recalled_vec[-1]['id'] == vec_mid and len(recalled_vec) == 2


def test_openai_compatible_chat_messages_serializes_tool_calls():
    from backend.ai_services.deepseek_provider import DeepSeekProvider

    provider = DeepSeekProvider('sk-test-key', model='deepseek-flash')
    fake_tc = types.SimpleNamespace(
        id='call_abc', type='function',
        function=types.SimpleNamespace(name='save_memory', arguments='{"category":"fact","content":"x"}'),
    )
    fake_usage = types.SimpleNamespace(
        prompt_tokens=100, completion_tokens=30, total_tokens=130,
        prompt_tokens_details=types.SimpleNamespace(cached_tokens=64),
        completion_tokens_details=None,
    )
    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        msg = types.SimpleNamespace(content=None, tool_calls=[fake_tc], reasoning_content=None)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], usage=fake_usage)

    provider.client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))
    res = provider.chat_messages(
        [{'role': 'user', 'content': 'hi'}],
        thinking_level='off',
        tools=[{'type': 'function', 'function': {'name': 'save_memory', 'parameters': {'type': 'object'}}}],
    )
    assert captured['tool_choice'] == 'auto'
    assert len(captured['tools']) == 1
    assert res['tool_calls'][0]['function']['name'] == 'save_memory'
    assert json.loads(res['tool_calls'][0]['function']['arguments'])['category'] == 'fact'
    assert res['cached_tokens'] == 64


class _ToolLoopProvider:
    """支持工具调用的假 Provider：第一轮主动 save_memory，第二轮输出自然正文。"""

    SUPPORTS_CHAT_TOOLS = True
    SUPPORTS_THINKING_LEVEL = True

    def __init__(self):
        self.calls = []

    def chat_messages(self, messages, temperature=0.9, max_tokens=900,
                      thinking_level='default', tools=None, **kwargs):
        self.calls.append({'messages': [dict(m) for m in messages], 'tools': tools, 'thinking_level': thinking_level})
        if len(self.calls) == 1:
            return {
                'text': '',
                'tool_calls': [{
                    'id': 'call_save_1', 'type': 'function',
                    'function': {
                        'name': 'save_memory',
                        'arguments': json.dumps({'category': 'event', 'content': '用户下周三要去北京出差', 'salience': 7}),
                    },
                }],
                'tokens_used': 120, 'input_tokens': 100, 'output_tokens': 20,
            }
        # 验证工具结果已经以 role=tool 的消息传回
        tool_msgs = [m for m in messages if m.get('role') == 'tool']
        assert tool_msgs and tool_msgs[-1]['tool_call_id'] == 'call_save_1'
        return {
            'text': '行，记下了，下周三去北京出差的事我心里有数了。',
            'tokens_used': 90, 'input_tokens': 80, 'output_tokens': 10,
        }


def test_agentic_tool_loop_saves_memory_and_merges_usage(test_user):
    uid = test_user['id']
    provider = _ToolLoopProvider()
    executor_called = []

    def executor(name, args):
        out, record = execute_memory_tool(uid, name, args)
        executor_called.append(name)
        return out, record

    sections = {
        'current_message': '我下周三要去北京出差三天',
        'text': '<agent_memories>\n（暂无）\n</agent_memories>',
        'memory_tool_executor': executor,
        'persona_prompt': '',
    }
    payload, usage = generate_deep_chat_response(uid, sections, mode='chat', provider=provider)
    assert executor_called == ['save_memory']
    assert payload['reply'].startswith('行，记下了')
    assert payload['memory_actions'] and payload['memory_actions'][0]['action'] == 'save'
    # 两次模型调用 token 合并统计
    assert usage['tokens_used'] == 210 and usage['input_tokens'] == 180
    stored = list_agent_memories(uid)
    assert any('北京出差' in m['content'] for m in stored)
    assert len(provider.calls) == 2
    assert provider.calls[0]['tools'] and provider.calls[0]['thinking_level'] == 'off'


def test_tool_loop_falls_back_when_endpoint_rejects_tools(test_user):
    uid = test_user['id']

    class _RejectToolsProvider:
        SUPPORTS_CHAT_TOOLS = True

        def __init__(self):
            self.calls = 0

        def chat_messages(self, messages, temperature=0.9, max_tokens=900, thinking_level='default', tools=None):
            self.calls += 1
            if tools:
                raise RuntimeError('400 tools not supported on this endpoint')
            return {'text': '没用工具也能正常聊：明天出门记得带伞。', 'tokens_used': 10, 'input_tokens': 6, 'output_tokens': 4}

    provider = _RejectToolsProvider()
    payload, _ = generate_deep_chat_response(
        uid, {'current_message': '明天天气怎样', 'text': '', 'memory_tool_executor': lambda n, a: ('{}', None)},
        mode='chat', provider=provider)
    assert provider.calls == 2 and payload['reply'].startswith('没用工具')


def test_reflection_respects_tombstones_pinned_guardrail_and_inner_note_isolation(test_user, monkeypatch):
    uid = test_user['id']
    pinned_id, _ = add_agent_memory(uid, 'fact', '永远记住我养了一只橘猫叫年糕', salience=9, pinned=True)
    old_id, _ = add_agent_memory(uid, 'event', '用户12月中旬在赶年终项目汇报', salience=5)
    tomb_id, _ = add_agent_memory(uid, 'preference', '我以后每周都写感恩日记', salience=4)
    archive_agent_memory(uid, tomb_id, reason='用户反悔了，要求忘掉', actor='user')

    from backend.services.companion import memory as svc

    def fake_reflect(user_id, user_message, assistant_reply, recent_context='', candidate_memories=None, provider=None):
        if '项目汇报时间同步' in user_message:
            assert any(c['id'] == old_id for c in candidate_memories), [c['content'] for c in candidate_memories]
            return {
                'ops': [{'op': 'update', 'memory_id': old_id, 'category': 'event', 'content': '用户年终项目汇报已提前到本周五', 'salience': 6, 'reason': '时间更新'}],
                'inner_note': '',
            }, {'tokens_used': 0}
        return {
            'ops': [
                # 置顶记忆不允许反思器归档（放首位验证护栏本身，不被每轮最多 3 条的上限截断）
                {'op': 'archive', 'memory_id': pinned_id, 'reason': '试图删置顶'},
                {'op': 'add', 'category': 'fact', 'content': '用户刚搬到杭州余杭区工作', 'salience': 6, 'reason': '自述搬迁'},
                # 这条已经被用户忘掉，反思器想偷偷加回来 → 必须被拦截
                {'op': 'add', 'category': 'preference', 'content': '我以后每周都写感恩日记', 'salience': 5, 'reason': '试图重加'},
                # 候选池需包含可更新的旧记忆：额外放在另一个独立反思调用验证 update
            ],
            'inner_note': '他提到换城市后睡眠变浅了，下次少讲大道理多关心作息。',
        }, {'tokens_used': 0}

    monkeypatch.setattr('backend.services.companion.memory.reflection.reflect_chat_memory', fake_reflect)
    result = process_memory_reflection(uid, '我下周去杭州余杭那边上班了，汇报也挪到这周五', '挺好，新环境慢慢适应。')
    assert result['added'] == 1 and result['updated'] == 0 and result['archived'] == 0

    assert is_user_forgotten(uid, '我以后每周都写感恩日记') is True
    assert get_agent_memory(uid, pinned_id)['status'] == 'active'
    # 单独的反思轮次验证 update 旧记忆
    result2 = process_memory_reflection(uid, '顺便把上次那个项目汇报时间同步一下', '收到。')
    assert result2['updated'] == 1
    assert get_agent_memory(uid, old_id)['content'] == '用户年终项目汇报已提前到本周五'

    notes = [l for l in list_agent_memory_logs(uid) if l['action'] == 'inner_note']
    assert notes and '睡眠变浅' in notes[0]['content']

    # 内心手记绝不进入对话上下文（防止自我回声强化）
    ctx = svc.build_agent_memory_context(uid, '今天好累啊想随便聊聊')
    assert '杭州余杭' in ctx['text'] or '年终项目汇报' in ctx['text'] or '橘猫' in ctx['text']
    assert '少讲大道理多关心作息' not in ctx['text']


def test_explicit_remember_and_forget_in_chat_shared_across_conversations(test_user):
    uid = test_user['id']
    _enable(uid)
    stub = _PlainProvider(replies=[
        '收到，这事我放心里了。', '装饰器可以用 functools.wraps 保留元信息。', '行，以后不提这个。',
    ])

    r1 = chat_general(uid, '记住：我对芒果过敏，一吃嘴唇就肿', mode='chat', provider=stub)
    assert r1['explicit_memory'] and r1['explicit_memory']['type'] == 'remember'
    assert r1['memory_actions'] == []  # 显式指令已写入，不再重复靠工具写
    assert '<agent_memories>' in stub.prompts[-1] and '芒果过敏' in stub.prompts[-1]

    # 跨场景验证：放在一篇完全不相关的上下文里也能因为置顶/高重要度或检索召回
    add_agent_memory(uid, 'fact', '养了一只叫年糕的橘猫，特别黏人', salience=9, pinned=True, source='manual')
    chat_general(uid, '帮我看看 Python 这段装饰器怎么写更干净', mode='chat', provider=stub)
    assert '年糕' in stub.prompts[-1]  # 与日常闲聊场景完全共享长期记忆

    r3 = chat_general(uid, '忘掉我对芒果过敏', mode='chat', provider=stub)
    assert r3['explicit_memory']['type'] == 'forget'
    assert r3['explicit_memory']['forgotten']
    from backend.services.companion.memory import recall_relevant_memories
    assert '芒果过敏' not in [m['content'] for m in recall_relevant_memories(uid, '芒果过敏')]


def test_blind_context_does_not_leak_agent_memories(test_user):
    uid = test_user['id']
    _enable(uid)
    add_agent_memory(uid, 'fact', '私密暗号：蓝色茶杯编号9527', salience=10, pinned=True)
    from backend.services.companion.living import build_blind_context
    settings = get_companion_settings(uid)
    blind = build_blind_context(uid, '帮我做个纯客观判断', settings)
    assert '蓝色茶杯编号9527' not in blind['text']


def test_feedback_up_saves_style_example_and_down_rewrites_message(test_user, client, monkeypatch):
    uid = test_user['id']
    _enable(uid)
    client.post('/login', data={'username': test_user['username'], 'password': test_user['password']})

    from backend.models import get_or_create_general_conversation
    conv = get_or_create_general_conversation(uid)
    add_companion_message(conv['id'], 'user', '今天方案又被老板打回来了，烦死了')
    assistant_msg = add_companion_message(
        conv['id'], 'assistant', '我听到你说方案被老板打回来了，听起来你现在很委屈，允许自己难过一下，你觉得呢？')

    # 👍 点赞（另一条消息）
    good_msg = add_companion_message(conv['id'], 'assistant', '老板今天是不是又临时改主意了？这确实挺磨人的。')
    resp_up = client.post(f'/api/companion/messages/{good_msg["id"]}/feedback', json={'action': 'up'})
    assert resp_up.status_code == 200
    assert resp_up.get_json()['feedback'] == 'up'
    examples = list_style_examples(uid)
    assert examples and '老板今天是不是又临时改主意了' in examples[0]['example_reply']

    llm_calls = []

    class _RewriteProvider:
        model = 'deepseek-flash'

        def chat_messages(self, messages, temperature=0.9, max_tokens=1600, thinking_level='default', **kw):
            llm_calls.append('rewrite')
            assert thinking_level == 'off'
            assert temperature >= 1.0  # 用更高温度避免改写完还是同一套话
            return {'text': '这版能过才怪，他改需求的时候就没想清楚。先别改稿了，今天先下班。', 'tokens_used': 50}

        def generate_text(self, prompt, **kwargs):
            llm_calls.append('lesson')
            assert '说话经验' in prompt
            return {'text': '{"lesson":"少用“我听到你说”复述开头，第一句直接给具体态度"}', 'tokens_used': 20}

    monkeypatch.setattr('backend.services.companion.memory.feedback._provider_for_user', lambda u, p=None: _RewriteProvider())

    # 轻量点踩：零模型调用、秒回不改正文，只记录原因
    resp_down = client.post(f'/api/companion/messages/{assistant_msg["id"]}/feedback', json={'action': 'down', 'reason': '太像心理咨询了'})
    assert resp_down.status_code == 200, resp_down.get_json()
    body = resp_down.get_json()
    assert body['message']['content'].startswith('我听到你说方案被老板打回来了')
    assert body['lesson'] == '' and body['message']['feedback'] == 'down'
    assert body['message']['meta']['feedback_reason'] == '太像心理咨询了'
    assert llm_calls == []
    stored = [m for m in list_companion_messages(conv['id']) if m['id'] == assistant_msg['id']][0]
    assert stored['content'].startswith('我听到你说方案被老板打回来了')

    # 显式点击重写：才调用模型重写并提炼说话经验
    resp_rw = client.post(f'/api/companion/messages/{assistant_msg["id"]}/feedback', json={'action': 'rewrite', 'reason': '太像心理咨询了'})
    assert resp_rw.status_code == 200, resp_rw.get_json()
    body = resp_rw.get_json()
    assert body['message']['content'].startswith('这版能过才怪')
    assert body['lesson'].startswith('少用“我听到你说”')
    assert body['message']['meta']['rewritten_from'].startswith('我听到你说')
    assert body['message']['feedback'] == 'down'
    assert llm_calls == ['rewrite', 'lesson']

    stored = [m for m in list_companion_messages(conv['id']) if m['id'] == assistant_msg['id']][0]
    assert stored['content'].startswith('这版能过才怪')

    # 差评提炼出的 style 经验进入下一轮动态上下文（且不带 example_reply 污染 few-shot 范本）
    from backend.services.companion.memory import build_agent_memory_context
    ctx = build_agent_memory_context(uid, '老板又提需求了')
    assert '少用“我听到你说”' in ctx['text']
    assert all('少用' not in ex['content'] for ex in ctx['style_examples'])

    # 不存在的消息 ID 走 400
    bad = client.post('/api/companion/messages/999999/feedback', json={'action': 'up'})
    assert bad.status_code == 400


def test_agent_memory_admin_api_and_migration_024_idempotent(client, test_user, tmp_path, monkeypatch):
    import sqlite3
    import backend.config as config
    from backend.migrations.migrate_companion_memory import migrate

    client.post('/login', data={'username': test_user['username'], 'password': test_user['password']})

    assert client.post('/api/companion/agent-memories', json={'content': 'x', 'category': 'bogus'}).status_code == 400
    assert client.post('/api/companion/agent-memories', json={'content': ''}).status_code == 400

    created = client.post('/api/companion/agent-memories', json={
        'content': '周末一般不带电脑回家', 'category': 'preference', 'pinned': True,
    })
    assert created.status_code == 201
    mid = created.get_json()['memory']['id']

    # 不传分类时由后台自动判断，后台不再要求用户选择分类
    auto_style = client.post('/api/companion/agent-memories', json={
        'content': '跟我说话少用反问句，也别讲大道理',
    })
    assert auto_style.status_code == 201
    assert auto_style.get_json()['memory']['category'] == 'style'
    auto_event = client.post('/api/companion/agent-memories', json={
        'content': '下周三要去北京出差三天',
    })
    assert auto_event.status_code == 201
    assert auto_event.get_json()['memory']['category'] == 'event'

    patched = client.patch(f'/api/companion/agent-memories/{mid}', json={'content': '周末不带电脑回家，除非特别紧急'})
    assert patched.status_code == 200
    assert patched.get_json()['memory']['pinned'] is True

    listed = client.get('/api/companion/agent-memories').get_json()
    assert any(m['id'] == mid for m in listed['memories'])
    assert isinstance(listed['logs'], list)

    deleted = client.delete(f'/api/companion/agent-memories/{mid}')
    assert deleted.status_code == 200
    after = client.get('/api/companion/agent-memories').get_json()
    assert all(m['id'] != mid for m in after['memories'])

    # 024 迁移在干净库上可重复执行且幂等（同时建 companion_messages 测试 feedback 列）
    db_path = tmp_path / 'm024.db'
    conn = sqlite3.connect(db_path)
    conn.execute('CREATE TABLE users (id INTEGER PRIMARY KEY)')
    conn.execute('CREATE TABLE companion_messages (id INTEGER PRIMARY KEY, content TEXT)')
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')
    assert migrate() is True
    assert migrate() is True
    conn = sqlite3.connect(db_path)
    cols = {r[1] for r in conn.execute('PRAGMA table_info(companion_messages)')}
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert 'feedback' in cols
    assert {'companion_agent_memories', 'companion_agent_memory_logs'} <= tables
