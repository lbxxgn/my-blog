"""伴侣自然对话（第一批）：多轮消息结构、思考强度透传、人设与模型覆盖、缓存前缀稳定性。"""
import types

import pytest

from backend.models import (
    get_companion_settings,
    update_companion_settings,
    get_or_create_general_conversation,
    add_companion_message,
)
from backend.services.companion.llm.understanding import CHAT_RESPONSE_MARKER
from backend.ai_services.deepseek_provider import DeepSeekProvider
from backend.ai_services.dashscope_provider import DashscopeProvider
from backend.services.companion.conversation import chat_general


def _enable(user_id):
    return update_companion_settings(user_id, enabled=True)


class _FakeCompletions:
    def __init__(self):
        self.kwargs = []

    def create(self, **kwargs):
        self.kwargs.append(kwargs)
        usage = types.SimpleNamespace(
            prompt_tokens=120,
            completion_tokens=40,
            total_tokens=160,
            prompt_tokens_details=types.SimpleNamespace(cached_tokens=80),
            completion_tokens_details=types.SimpleNamespace(reasoning_tokens=12),
        )
        choice = types.SimpleNamespace(message=types.SimpleNamespace(content='  先喝口水，不急着今天想明白。  '))
        return types.SimpleNamespace(choices=[choice], usage=usage)


def _mock_client(provider):
    completions = _FakeCompletions()
    provider.client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=completions))
    return completions


def test_deepseek_thinking_level_passed_via_extra_body():
    provider = DeepSeekProvider('sk-test-key', model='deepseek-flash')
    completions = _mock_client(provider)

    res = provider.chat_messages(
        [{'role': 'system', 'content': 's'}, {'role': 'user', 'content': 'hi'}],
        temperature=0.95, max_tokens=900, thinking_level='off')
    assert res['text'] == '先喝口水，不急着今天想明白。'
    assert res['cached_tokens'] == 80
    assert res['reasoning_tokens'] == 12
    assert completions.kwargs[-1]['extra_body'] == {
        'thinking': {'type': 'disabled'}, 'reasoning_effort': 'none'}
    assert completions.kwargs[-1]['temperature'] == 0.95

    provider.generate_text('test', thinking_level='low')
    assert completions.kwargs[-1]['extra_body'] == {
        'thinking': {'type': 'enabled'}, 'reasoning_effort': 'low'}

    # 默认档位不注入任何私有参数，保持非 DeepSeek 及默认行为零回归
    provider.generate_text('test')
    assert 'extra_body' not in completions.kwargs[-1]

    # DashScope 使用自己的 enable_thinking 参数，不混用 DeepSeek 字段
    ds_provider = DashscopeProvider('sk-test-key')
    ds_completions = _mock_client(ds_provider)
    ds_provider.generate_text('test', thinking_level='off')
    assert ds_completions.kwargs[-1]['extra_body'] == {'enable_thinking': False}
    ds_provider.generate_text('test', thinking_level='high')
    assert ds_completions.kwargs[-1]['extra_body'] == {'enable_thinking': True}
    ds_provider.generate_text('test')
    assert 'extra_body' not in ds_completions.kwargs[-1]


def test_chat_messages_supports_legacy_openai_sdk_via_extra_body():
    provider = DeepSeekProvider('sk-test-key', model='deepseek-v4-pro')
    completions = _mock_client(provider)
    # max 档位与非思考关档都走 extra_body，不依赖 SDK 顶层 reasoning_effort 参数
    provider.chat_messages([{'role': 'user', 'content': 'x'}], thinking_level='max')
    assert completions.kwargs[-1]['extra_body']['reasoning_effort'] == 'max'
    with pytest.raises(ValueError):
        provider.chat_messages([{'role': 'user', 'content': 'x'}], thinking_level='bogus')


class _NativeChatProvider:
    SUPPORTS_THINKING_LEVEL = True

    def __init__(self, model='deepseek-flash'):
        self.model = model
        self.calls = []
        self.replies = iter([
            '今天先别硬撑了，回去躺平半小时不丢人。',
            '那就别急着辞职，先把手里的简历投出去三份看看水温。',
            '关了思考我也直说：你这是在绕弯子。',
        ])

    def chat_messages(self, messages, temperature=0.7, max_tokens=2000, thinking_level='default'):
        self.calls.append({
            'messages': [dict(m) for m in messages],
            'temperature': temperature,
            'max_tokens': max_tokens,
            'thinking_level': thinking_level,
            'model': self.model,
        })
        return {
            'text': next(self.replies),
            'tokens_used': 50, 'input_tokens': 40, 'output_tokens': 10,
            'model': self.model, 'cost': 0, 'currency': 'CNY',
        }

    def generate_text(self, prompt, system_prompt=None, temperature=0.7, max_tokens=2000):
        raise AssertionError('原生 chat_messages 路径不应再调用 generate_text 做单条 prompt 生成')


def test_native_multiturn_persona_thinking_and_model_override(test_user):
    user_id = test_user['id']
    _enable(user_id)
    conv = get_or_create_general_conversation(user_id)
    add_companion_message(conv['id'], 'user', '上次说到想换组')
    add_companion_message(conv['id'], 'assistant', '上次说的那个换组想法，后来跟主管聊了吗？')

    update_companion_settings(
        user_id, enabled=True,
        persona_prompt='你叫阿迟，跟作者认识两年，说话直、不爱讲道理。',
        chat_model='deepseek-v4-pro',
    )
    provider = _NativeChatProvider(model='deepseek-flash')

    r1 = chat_general(user_id, '今天好累，一句话都不想说', mode='chat', provider=provider)
    assert r1['answer'] == '今天先别硬撑了，回去躺平半小时不丢人。'
    assert len(provider.calls) == 1
    call1 = provider.calls[0]
    msgs = call1['messages']
    assert msgs[0]['role'] == 'system'
    assert '你叫阿迟' in msgs[0]['content']
    # 真实角色历史：上一轮的 assistant 回复出现在 role=assistant 消息里，而不是塞进 user 文本
    assistant_msgs = [m for m in msgs[1:-1] if m['role'] == 'assistant']
    assert any('后来跟主管聊了吗' in m['content'] for m in assistant_msgs)
    assert msgs[-1]['role'] == 'user'
    assert '今天好累' in msgs[-1]['content']
    assert CHAT_RESPONSE_MARKER in msgs[-1]['content']
    # 动态资料只放在末尾最后一条 user 消息里，system 前缀保持稳定以利 KV cache 命中
    assert '<context_for_this_turn>' in msgs[-1]['content']
    assert '<context_for_this_turn>' not in msgs[0]['content']
    assert call1['thinking_level'] == 'off'
    assert call1['temperature'] == 0.95
    assert call1['model'] == 'deepseek-v4-pro'
    # 覆盖模型在浅拷贝上生效，不污染传入的共享 provider 实例
    assert provider.model == 'deepseek-flash'

    # 第二轮 decision：auto 档位给 low，且 system 前缀与第一轮完全一致（前缀缓存友好）
    r2 = chat_general(user_id, '那我要不要辞职换方向？', mode='decision', provider=provider)
    assert r2['answer']
    call2 = provider.calls[-1]
    assert call2['messages'][0]['content'] == call1['messages'][0]['content']
    assert call2['thinking_level'] == 'low'

    # 用户手动指定始终关闭思考时覆盖 auto
    update_companion_settings(user_id, enabled=True, chat_thinking_level='off')
    chat_general(user_id, '再帮我看看决定', mode='decision', provider=provider)
    assert provider.calls[-1]['thinking_level'] == 'off'


def test_short_casual_chat_skips_llm_rerank_and_keeps_persona_consistent(test_user):
    user_id = test_user['id']
    _enable(user_id)
    provider = _NativeChatProvider()

    chat_general(user_id, '食堂今天的面太咸了', mode='chat', provider=provider)
    first_system = provider.calls[0]['messages'][0]['content']
    # 随口闲聊只做 1 次对话生成调用（不做证据重排、不做额外总结/重试调用）
    assert len(provider.calls) == 1
    chat_general(user_id, '哈哈也是，今天就这样吧', mode='chat', provider=provider)
    assert len(provider.calls) == 2
    assert provider.calls[1]['messages'][0]['content'] == first_system


def test_practical_short_and_detailed_turns_use_different_response_strategies(test_user, monkeypatch):
    user_id = test_user['id']
    _enable(user_id)
    provider = _NativeChatProvider()
    provider.replies = iter([
        '用 `docker ps`，加上 `-a` 可以看到已经停止的容器。',
        '嗯，这就对了。',
        '先把一周拆成三次二十分钟：周一快走、周三力量、周五快走，完成后再加码。',
    ])

    def unexpected_retrieval(*_args, **_kwargs):
        raise AssertionError('通用实际问题不应检索个人记录')

    monkeypatch.setattr(
        'backend.services.companion.understanding.deep_chat.retrieve_evidence_candidates', unexpected_retrieval)

    practical = chat_general(
        user_id, 'Docker 怎么查看正在运行的容器？', mode='chat', provider=provider)
    assert practical['agenda'] == 'solve'
    practical_call = provider.calls[-1]
    practical_prompt = practical_call['messages'][-1]['content']
    assert '第一句就先给结论、做法或可用结果' in practical_prompt
    assert '不强行共情' in practical_prompt
    assert '长度以把问题解决为准' in practical_prompt
    assert '通用知识可以直接回答' in practical_call['messages'][0]['content']
    assert practical_call['thinking_level'] == 'low'
    assert practical_call['max_tokens'] == 4800

    chat_general(user_id, '哈哈，懂了', mode='chat', provider=provider)
    short_call = provider.calls[-1]
    short_prompt = short_call['messages'][-1]['content']
    assert '用几个字到两句自然接住即可' in short_prompt
    assert '不主动总结、上课或追问' in short_prompt
    assert short_call['thinking_level'] == 'off'
    assert short_call['max_tokens'] == 2800

    chat_general(
        user_id, '帮我制定一份详细的一周锻炼计划，每天只有二十分钟',
        mode='chat', provider=provider)
    detailed_call = provider.calls[-1]
    detailed_prompt = detailed_call['messages'][-1]['content']
    assert '对方明确要求展开' in detailed_prompt
    assert '不受日常闲聊的默认长度限制' in detailed_prompt
    assert detailed_call['thinking_level'] == 'low'
    assert detailed_call['max_tokens'] == 8192


def test_settings_new_fields_validation_and_api(client, test_user):
    user_id = test_user['id']
    client.post('/login', data={'username': test_user['username'], 'password': test_user['password']})

    saved = update_companion_settings(
        user_id, enabled=True, persona_prompt='  说话简短点。  ',
        chat_thinking_level='low', chat_model=' deepseek-v4-pro ')
    assert saved['persona_prompt'] == '说话简短点。'
    assert saved['chat_thinking_level'] == 'low'
    assert saved['chat_model'] == 'deepseek-v4-pro'

    assert get_companion_settings(user_id)['chat_model'] == 'deepseek-v4-pro'

    with pytest.raises(ValueError):
        update_companion_settings(user_id, enabled=True, chat_thinking_level='extreme')
    with pytest.raises(ValueError):
        update_companion_settings(user_id, enabled=True, persona_prompt='x' * 1501)
    with pytest.raises(ValueError):
        update_companion_settings(user_id, enabled=True, chat_model='bad\nmodel')

    bad_resp = client.post('/api/companion/settings', json={'chat_thinking_level': 'turbo'})
    assert bad_resp.status_code == 400

    ok_resp = client.post('/api/companion/settings', json={
        'persona_prompt': '像损友一样说话', 'chat_thinking_level': 'off', 'chat_model': '',
    })
    assert ok_resp.status_code == 200
    body = ok_resp.get_json()
    assert body['settings']['persona_prompt'] == '像损友一样说话'
    assert body['settings']['chat_thinking_level'] == 'off'


def test_migration_023_is_idempotent(tmp_path, monkeypatch):
    import sqlite3
    import backend.config as config
    from backend.migrations.migrate_companion_voice import migrate

    db_path = tmp_path / 'm023.db'
    conn = sqlite3.connect(db_path)
    conn.execute('CREATE TABLE companion_settings (user_id INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 0)')
    conn.execute('INSERT INTO companion_settings VALUES (1, 1)')
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

    migrate()
    migrate()

    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT enabled, persona_prompt, chat_thinking_level, chat_model FROM companion_settings WHERE user_id = 1"
    ).fetchone()
    conn.close()
    assert row == (1, '', 'auto', '')
