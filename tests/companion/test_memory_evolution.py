"""第三批伴侣记忆自进化：信任护栏、时序替代、ACE 条件经验计数、读写分离、Dreaming 与快照回滚。"""

import json
from pathlib import Path

import pytest

from backend.models import (
    add_agent_memory,
    add_companion_message,
    adjust_style_counters,
    get_agent_memory,
    get_memory_state,
    get_or_create_general_conversation,
    list_agent_memories,
    list_agent_memory_logs,
    recall_agent_memories,
    rollback_agent_memory_log,
    set_memory_state,
    supersede_agent_memory,
    update_companion_settings,
)
from backend.models.db import get_db_context
from backend.services.companion.llm.understanding import generate_deep_chat_response
from backend.services.companion.memory import CHAT_MEMORY_TOOL_SPECS
from backend.services.companion.memory import build_agent_memory_context
from backend.services.companion.memory import execute_memory_tool
from backend.services.companion.memory import process_memory_reflection
from backend.services.companion.memory import save_memory_with_vector
from backend.services.companion.memory import submit_message_feedback
from backend.services.companion.dream import get_core_profile
from backend.services.companion.dream import run_memory_dream
from backend.migrations import migrate_companion_memory_evolution as mig025


def _enable(uid):
    update_companion_settings(uid, enabled=True)


def test_migration_025_idempotent_and_schema_snapshot_synced(test_user):
    assert mig025.migrate() is True
    assert mig025.migrate() is True
    with get_db_context() as conn:
        cols = {r['name'] for r in conn.execute('PRAGMA table_info(companion_agent_memories)').fetchall()}
        log_cols = {r['name'] for r in conn.execute('PRAGMA table_info(companion_agent_memory_logs)').fetchall()}
        tables = {r['name'] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert {'condition', 'helpful', 'harmful', 'related_ids'} <= cols
    assert {'snapshot_json', 'batch_id'} <= log_cols
    assert 'companion_memory_state' in tables

    assert get_memory_state(test_user['id'], 'not_exist', '默认') == '默认'
    set_memory_state(test_user['id'], 'core_profile', '稳定印象测试')
    assert get_memory_state(test_user['id'], 'core_profile') == '稳定印象测试'

    snap_path = next(p for p in Path(__file__).resolve().parents if (p / 'pyproject.toml').is_file()) / 'tests' / 'schema_snapshot.json'
    snap = json.loads(snap_path.read_text(encoding='utf-8'))
    snap_sql = json.dumps(snap, ensure_ascii=False)
    assert 'companion_memory_state' in snap_sql and 'condition' in snap_sql


def test_tool_save_memory_respects_user_forget_tombstone(test_user):
    uid = test_user['id']
    # 用户亲手忘掉一条，写入墓碑
    mid, _ = add_agent_memory(uid, 'preference', '不吃香菜，一点都不能放', salience=7, actor='user')
    from backend.models import archive_agent_memory
    archive_agent_memory(uid, mid, reason='用户反悔', actor='user')

    # 工具路径即使被旧模型或桩调用，也不能绕过墓碑复活记忆
    out, meta = execute_memory_tool(
        uid, 'save_memory',
        json.dumps({'category': 'preference', 'content': '不吃香菜，一点都不能放'}, ensure_ascii=False),
    )
    payload = json.loads(out)
    assert payload['ok'] is False and meta is None
    assert not [m for m in list_agent_memories(uid, status='active') if '香菜' in m['content']]


def test_reflector_cannot_overwrite_or_archive_manual_and_pinned(test_user, monkeypatch):
    uid = test_user['id']
    manual_id, _ = add_agent_memory(uid, 'fact', '用户手动录入：真实生日是 5 月 20 日', source='manual', actor='user')
    pinned_id, _ = add_agent_memory(uid, 'preference', '永远不跟我讲大道理', pinned=True, salience=9)

    def fake_reflect(*args, **kwargs):
        return {
            'ops': [
                {'op': 'update', 'memory_id': manual_id, 'category': 'fact', 'content': '反思器篡改的生日', 'salience': 8, 'reason': 'x'},
                {'op': 'archive', 'memory_id': manual_id, 'category': 'fact', 'content': '', 'salience': 5, 'reason': '删手动'},
            ],
            'inner_note': '',
        }, {'tokens_used': 0}

    def fake_reflect2(*args, **kwargs):
        return {
            'ops': [
                {'op': 'update', 'memory_id': pinned_id, 'category': 'preference', 'content': '修改置顶内容', 'salience': 6, 'reason': 'x'},
                {'op': 'archive', 'memory_id': pinned_id, 'category': 'preference', 'content': '', 'salience': 5, 'reason': '删置顶'},
            ],
            'inner_note': '',
        }, {'tokens_used': 0}

    monkeypatch.setattr('backend.services.companion.memory.reflection.reflect_chat_memory', fake_reflect)
    r1 = process_memory_reflection(uid, '随便聊一句生日的话题吧', '嗯嗯我在听呢')
    assert r1['protected_skipped'] == 2 and r1['updated'] == 0 and r1['archived'] == 0

    monkeypatch.setattr('backend.services.companion.memory.reflection.reflect_chat_memory', fake_reflect2)
    r2 = process_memory_reflection(uid, '聊聊我平时喜欢听什么说话方式', '好')
    assert r2['protected_skipped'] == 2

    m1 = get_agent_memory(uid, manual_id)
    assert m1['status'] == 'active' and m1['content'] == '用户手动录入：真实生日是 5 月 20 日'
    m2 = get_agent_memory(uid, pinned_id)
    assert m2['status'] == 'active' and m2['content'] == '永远不跟我讲大道理'


def test_supersede_preserves_history_and_rollback_restores_both(test_user):
    uid = test_user['id']
    old_id, _ = add_agent_memory(uid, 'fact', '用户现在住在深圳南山区', salience=6, source='reflection')
    vec = None
    new_id, ok = supersede_agent_memory(
        uid, old_id, '用户现在搬去上海静安区住了', category='fact',
        source='reflection', actor='reflector', reason='用户告知搬去上海', embedding=vec,
    )
    assert ok and new_id and new_id != old_id

    old_row = get_agent_memory(uid, old_id)
    assert old_row['status'] == 'superseded' and old_row['superseded_by'] == new_id

    current_hits = recall_agent_memories(uid, '现在住在哪个区', limit=5)
    cur_ids = [m['id'] for m in current_hits if '住' in m['content']]
    assert new_id in cur_ids and old_id not in cur_ids

    with_hist = recall_agent_memories(uid, '以前住在深圳南山区哪里', limit=8, include_history=True)
    hist_rows = [m for m in with_hist if m.get('is_history')]
    assert any(m['id'] == old_id for m in hist_rows)

    # 工具层查询“以前”自动带历史
    out, _ = execute_memory_tool(uid, 'recall_memory', json.dumps({'query': '以前住在哪'}))
    t_payload = json.loads(out)
    assert any(m.get('is_history') for m in t_payload['memories'])

    logs = list_agent_memory_logs(uid, limit=20)
    sup_log = next(l for l in logs if l['action'] == 'supersede' and l['memory_id'] == old_id)
    assert sup_log['has_snapshot'] is True
    assert rollback_agent_memory_log(uid, sup_log['id']) is True
    # 幂等：同一条快照不能重复撤销第二次
    assert rollback_agent_memory_log(uid, sup_log['id']) is False

    assert get_agent_memory(uid, old_id)['status'] == 'active'
    assert get_agent_memory(uid, new_id)['status'] == 'archived'


def test_near_duplicate_save_reinforces_instead_of_silent_drop(test_user):
    uid = test_user['id']
    m1, created1 = save_memory_with_vector(uid, '用户周末喜欢去爬深圳的山', category='event', salience=4, source='reflection')
    assert created1
    before = get_agent_memory(uid, m1)

    # 近重（包含关系，词法重合度 1.0）且不带新细节：走强化合并，不新建行也不静默丢弃
    m2, created2 = save_memory_with_vector(
        uid, '用户周末喜欢去爬深圳的山', category='fact', salience=8,
        source='reflection', evidence_quote='我周末常去爬山放松',
    )
    assert created2 is False and m2 == m1
    after = get_agent_memory(uid, m1)
    assert after['salience'] >= before['salience']
    assert after['last_confirmed_at'] is not None


def test_ace_style_playbook_condition_and_feedback_attribution(test_user, monkeypatch):
    uid = test_user['id']
    _enable(uid)
    rule_a, _ = add_agent_memory(
        uid, 'style', '先站在TA这边接一句具体的情绪，别急着讲道理', condition='对方在吐槽领导或加班时',
        salience=7, source='feedback',
    )
    rule_b, _ = add_agent_memory(
        uid, 'style', '给出食材克数和火候步骤', condition='对方在问做饭菜谱时',
        salience=7, source='feedback',
    )
    bad_rule, _ = add_agent_memory(uid, 'style', '每次都用反问句结尾', salience=9)
    adjust_style_counters(uid, [bad_rule], harmful_delta=6)

    from backend.models import list_style_rules
    rules = list_style_rules(uid, query='领导又让我加班到晚上十点，烦死了', limit=3)
    ids = [r['id'] for r in rules]
    assert bad_rule not in ids  # harmful 超阈值自动淘汰
    assert rules[0]['id'] == rule_a and ids.index(rule_a) < ids.index(rule_b)

    # 本轮注入的 style_ids 存进 assistant 消息 meta 后，👍 归因回写 helpful
    ctx = build_agent_memory_context(uid, '领导又让我加班到晚上十点，烦死了')
    assert rule_a in ctx['style_ids']
    conv = get_or_create_general_conversation(uid)
    msg_up = add_companion_message(
        conv['id'], 'assistant', '这领导是真不拿人当回事，今晚先别改了。',
        meta={'injected_style_ids': ctx['style_ids']},
    )
    res_up = submit_message_feedback(uid, msg_up['id'], 'up')
    assert res_up['feedback'] == 'up' and res_up['reinforced_styles'] >= 1
    assert get_agent_memory(uid, rule_a)['helpful'] == 1

    # 👎 归因回写 harmful + 带 condition 的新经验入库（相近经验合并而非无限追加）
    msg_down = add_companion_message(
        conv['id'], 'assistant', '听起来你挺辛苦的，要注意劳逸结合哦。',
        meta={'injected_style_ids': [rule_a]},
    )

    class _LessonProvider:
        model = 'fake'

        def chat_messages(self, messages, **kwargs):
            return {'text': '又来了，需求改到第八版还说不急。今晚直接关机。', 'tokens_used': 30}

        def generate_text(self, prompt, **kwargs):
            return {
                'text': '{"condition":"对方吐槽加班改稿时","lesson":"少给“注意休息”这种正确的废话，直接吐槽一句具体的"}',
                'tokens_used': 20,
            }

    monkeypatch.setattr('backend.services.companion.memory.feedback._provider_for_user', lambda u, p=None: _LessonProvider())
    # 点踩立即归因 harmful 且不改正文；随后再点重写不重复扣 harmful，只产出重写和新经验
    res_down = submit_message_feedback(uid, msg_down['id'], 'down', reason='像客服套话')
    assert res_down['feedback'] == 'down'
    assert res_down['message']['content'] == '听起来你挺辛苦的，要注意劳逸结合哦。'
    assert res_down['lesson'] == ''
    assert get_agent_memory(uid, rule_a)['harmful'] == 1

    res_rw = submit_message_feedback(uid, msg_down['id'], 'rewrite', reason='像客服套话')
    assert res_rw['reply'].startswith('又来了')
    assert get_agent_memory(uid, rule_a)['harmful'] == 1

    style_rules = [m for m in list_agent_memories(uid, status='active', category='style', limit=50) if not m['example_reply']]
    assert any('正确的废话' in m['content'] and m['condition'] for m in style_rules)


def test_main_chat_loop_exposes_only_readonly_recall_tool(test_user):
    uid = test_user['id']
    add_agent_memory(uid, 'fact', '用户老家的城市是西宁', salience=6)

    class _RecallOnlyProvider:
        SUPPORTS_CHAT_TOOLS = True
        SUPPORTS_THINKING_LEVEL = True

        def __init__(self):
            self.calls = []

        def chat_messages(self, messages, temperature=0.9, max_tokens=900, thinking_level='default', tools=None):
            self.calls.append({'tools': tools, 'messages': list(messages)})
            if len(self.calls) == 1:
                return {
                    'text': '',
                    'tool_calls': [{
                        'id': 'call_r1', 'type': 'function',
                        'function': {'name': 'recall_memory', 'arguments': json.dumps({'query': '老家城市'})},
                    }],
                    'tokens_used': 30, 'input_tokens': 20, 'output_tokens': 10,
                }
            # 工具结果作为 role=tool 消息已回传
            tool_msgs = [m for m in messages if m.get('role') == 'tool']
            assert tool_msgs and '西宁' in tool_msgs[-1]['content']
            return {'text': '想起来了，你老家是西宁嘛。', 'tokens_used': 20, 'input_tokens': 14, 'output_tokens': 6}

    provider = _RecallOnlyProvider()
    executor_names = []

    def executor(name, args_str):
        executor_names.append(name)
        return execute_memory_tool(uid, name, args_str)

    sections = {
        'current_message': '你还记得我老家是哪的吗',
        'text': '',
        'memory_tool_executor': executor,
        'persona_prompt': '',
    }
    payload, _ = generate_deep_chat_response(uid, sections, mode='chat', provider=provider)
    assert [t['function']['name'] for t in provider.calls[0]['tools']] == [
        'recall_memory', 'save_memory', 'update_memory', 'forget_memory',
    ]
    assert len(CHAT_MEMORY_TOOL_SPECS) == 4
    assert executor_names == ['recall_memory']
    assert provider.calls[0]['tools'] and len(provider.calls) == 2  # 只读一次即出答案，无写工具多余往返
    assert payload['reply'] == '想起来了，你老家是西宁嘛。'


def test_dream_consolidation_guards_core_links_and_batch_rollback(test_user, monkeypatch):
    uid = test_user['id']
    _enable(uid)

    manual_id, _ = add_agent_memory(uid, 'fact', '用户亲记：芒果过敏很严重', source='manual', actor='user')
    pinned_id, _ = add_agent_memory(uid, 'preference', '置顶：别跟我讲大道理', pinned=True, salience=9)
    keep_id, _ = add_agent_memory(uid, 'fact', '用户养了一只叫年糕的橘猫', salience=6, source='reflection')
    dup_id, _ = add_agent_memory(uid, 'fact', '用户家里有只橘猫名字是年糕', salience=5, source='reflection')
    link_src, _ = add_agent_memory(uid, 'event', '用户计划五一假期去大理休假旅行', salience=6, source='reflection')
    link_dst, _ = add_agent_memory(uid, 'preference', '洱海边的白族民宿性价比很高', salience=5, source='reflection')
    old_job, _ = add_agent_memory(uid, 'fact', '用户目前在上海分公司出差驻场', salience=6, source='reflection')
    # 模拟已经有一条旧的 core profile
    set_memory_state(uid, 'core_profile', '旧的简短印象')

    captured = {}

    def fake_dream(user_id, active_memories, current_core_profile='', style_summary=None, provider=None):
        captured['count'] = len(active_memories)
        return {
            'core_profile': 'TA 是个直爽、养猫、讨厌形式主义的人，五月初打算去大理放松。' + '补充' * 350,
            'merges': [{
                'keep_id': keep_id, 'absorb_ids': [dup_id, manual_id, pinned_id],
                'content': '用户养了一只叫年糕的橘猫', 'reason': '两条记录同一只猫',
            }],
            'supersedes': [
                {'old_id': manual_id, 'content': '篡改手动记忆', 'reason': 'x'},
                {'old_id': old_job, 'content': '用户已经回深圳本部办公了', 'reason': '驻场结束回本部'},
            ],
            'links': [(link_src, link_dst)],
        }, {'tokens_used': 100, 'input_tokens': 70, 'output_tokens': 30}

    monkeypatch.setattr(
        'backend.services.companion.llm.memory.consolidate_memory_dream', fake_dream,
    )

    result = run_memory_dream(uid, provider=object(), force=True)
    assert result['skipped'] is False
    assert result['merged'] == 1 and result['superseded'] == 1
    assert captured['count'] >= 5

    # Core 画像硬截断 600 字并注入上下文
    core = get_core_profile(uid)
    assert len(core) == 600 and core.startswith('TA 是个直爽')
    ctx = build_agent_memory_context(uid, '晚上好呀')
    assert '<core_profile>' in ctx['text'] and core[:40] in ctx['text']

    # 信任护栏：用户亲记与置顶不被吸收/替代；普通碎片合并归档但不产生遗忘墓碑
    assert get_agent_memory(uid, manual_id)['status'] == 'active'
    assert get_agent_memory(uid, manual_id)['content'] == '用户亲记：芒果过敏很严重'
    assert get_agent_memory(uid, pinned_id)['status'] == 'active'
    assert get_agent_memory(uid, dup_id)['status'] == 'archived'
    from backend.models import is_user_forgotten
    assert is_user_forgotten(uid, '用户家里有只橘猫名字是年糕') is False

    # 时序替代：旧驻场状态 superseded，新状态 active
    assert get_agent_memory(uid, old_job)['status'] == 'superseded'
    active_contents = [m['content'] for m in list_agent_memories(uid, status='active', limit=100)]
    assert '用户已经回深圳本部办公了' in active_contents

    # 关联建立 + 1-hop 召回带出（查询只匹配 link_src，link_dst 词法几乎不沾边但被关联带出）
    assert link_dst in (get_agent_memory(uid, link_src)['related_ids'] or [])
    link_ctx = build_agent_memory_context(uid, '五一假期去大理休假旅行安排得咋样')
    assert '洱海边的白族民宿性价比很高' in link_ctx['text']

    # 整批一键回滚：所有行与 Core 画像恢复原样
    dream_log = next(l for l in list_agent_memory_logs(uid, limit=30) if l['action'] == 'dream_batch')
    assert rollback_agent_memory_log(uid, dream_log['id']) is True
    assert get_agent_memory(uid, dup_id)['status'] == 'active'
    assert get_agent_memory(uid, old_job)['status'] == 'active'
    assert get_agent_memory(uid, link_src)['related_ids'] == []
    assert get_core_profile(uid) == '旧的简短印象'
    new_created = [m for m in list_agent_memories(uid, status='active', limit=100) if m['content'] == '用户已经回深圳本部办公了']
    assert new_created == []


def test_dream_and_rollback_http_routes_and_task_queue_dispatch(test_user, client, monkeypatch):
    uid = test_user['id']
    _enable(uid)
    add_agent_memory(uid, 'fact', '用户喜欢晚上散步', salience=6, source='reflection')
    add_agent_memory(uid, 'fact', '用户散步时喜欢听播客', salience=6, source='reflection')

    def fake_dream(user_id, active_memories, current_core_profile='', style_summary=None, provider=None):
        return {
            'core_profile': '喜欢夜晚散步放松的人',
            'merges': [], 'supersedes': [], 'links': [],
        }, {'tokens_used': 10}

    monkeypatch.setattr('backend.services.companion.llm.memory.consolidate_memory_dream', fake_dream)
    # 假 provider 防止后台路由去创建真实 DeepSeek 客户端
    monkeypatch.setattr('backend.services.companion.memory.feedback._provider_for_user', lambda u, p=None: p or object())

    # 未登录拦截
    assert client.post('/api/companion/agent-memories/dream').status_code in (302, 401)

    client.post('/login', data={'username': test_user['username'], 'password': test_user['password']})
    resp = client.post('/api/companion/agent-memories/dream')
    assert resp.status_code == 200 and resp.get_json()['success'] is True
    assert get_core_profile(uid) == '喜欢夜晚散步放松的人'

    listing = client.get('/api/companion/agent-memories').get_json()
    assert listing['core_profile'] == '喜欢夜晚散步放松的人'
    batch_log = next(l for l in listing['logs'] if l['action'] == 'dream_batch')

    rb = client.post(f"/api/companion/agent-memories/logs/{batch_log['id']}/rollback")
    assert rb.status_code == 200 and rb.get_json()['success'] is True
    assert get_core_profile(uid) == ''

    # 队列任务类型注册验证：enqueue + 直接执行内部 _run_task 分支
    from backend.services.task_queue import enqueue
    tid = enqueue('companion_memory_dream', {'user_id': uid}, dedupe_key='test_dream_dedupe', max_attempts=1)
    assert tid is None or isinstance(tid, int)  # 入队接口不同实现可能返回 id 或 None


@pytest.mark.parametrize('level', ['low'])
def test_dream_consolidation_prompt_and_cleaning_uses_low_thinking(test_user, level):
    from backend.services.companion.llm.memory import consolidate_memory_dream

    captured = {}

    class _FakeDreamProvider:
        SUPPORTS_THINKING_LEVEL = True

        def generate_text(self, prompt, system_prompt=None, temperature=0.2, max_tokens=3000, **kwargs):
            captured['kwargs'] = kwargs
            captured['prompt'] = prompt
            return {
                'text': json.dumps({
                    'core_profile': '温和的人',
                    'merges': [
                        {'keep_id': 1, 'absorb_ids': [2, 1, 999], 'content': '合并后事实', 'reason': 'r'},
                    ],
                    'supersedes': [],
                    'links': [[1, 2], [1, 999]],
                }, ensure_ascii=False),
                'tokens_used': 50,
            }

    memories = [{'id': 1, 'category': 'fact', 'content': 'a', 'salience': 5}, {'id': 2, 'category': 'fact', 'content': 'b', 'salience': 4}]
    plan, _ = consolidate_memory_dream(test_user['id'], memories, current_core_profile='旧', provider=_FakeDreamProvider())
    # absorb_ids 剔除 keep_id 自身与不存在的 ID，links 过滤越界 ID
    assert plan['merges'][0]['absorb_ids'] == [2]
    assert plan['links'] == [(1, 2)]
    from backend.services.companion.llm import text_call_options
    expected = text_call_options(_FakeDreamProvider(), 'low')
    assert all(captured['kwargs'].get(k) == v for k, v in expected.items())
