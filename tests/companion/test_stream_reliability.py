"""智能体对话流式可靠性：触顶续写、断点恢复、部分保留、安全 Markdown HTML 与 finish_reason。"""

import json
from types import SimpleNamespace

from backend.models import list_companion_messages, update_companion_settings


def _enable_companion(uid):
    update_companion_settings(uid, enabled=True, include_private=False, include_unpublished=False)


def _login(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user['id']
        sess['username'] = user['username']


class _ScriptStreamProvider:
    SUPPORTS_CHAT_TOOLS = False
    model = 'fake-stream-reliable'

    def __init__(self, stream_scripts, nonstream_items=None):
        self.stream_scripts = list(stream_scripts)
        self.nonstream_items = list(nonstream_items or [])
        self.stream_calls = []
        self.nonstream_calls = []

    def chat_messages_stream(self, messages, **kwargs):
        self.stream_calls.append(list(messages))
        idx = min(len(self.stream_calls) - 1, len(self.stream_scripts) - 1)
        script = self.stream_scripts[idx]
        for item in script:
            if isinstance(item, Exception):
                raise item
            yield item

    def chat_messages(self, messages, **kwargs):
        self.nonstream_calls.append(list(messages))
        if not self.nonstream_items:
            return {'text': '兜底回复', 'finish_reason': 'stop', 'tokens_used': 10}
        item = self.nonstream_items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _patch_provider(monkeypatch, prov):
    monkeypatch.setattr(
        'backend.services.companion.llm.understanding.chat._provider',
        lambda u, p=None: prov,
    )
    monkeypatch.setattr(
        'backend.services.agent.models.resolve_role_provider',
        lambda u, role, provider=None: provider or prov,
    )


def _done(finish='stop', out_tokens=20):
    return {
        'type': 'done', 'finish_reason': finish,
        'usage': {'input_tokens': 10, 'output_tokens': out_tokens, 'tokens_used': 10 + out_tokens, 'model': 'fake'},
    }


class TestStreamCompletionReliability:
    def test_finish_reason_length_auto_continues_without_losing_prefix(self, test_user, monkeypatch):
        from backend.services.companion.conversation import chat_general
        uid = test_user['id']
        _enable_companion(uid)
        prov = _ScriptStreamProvider([
            [{'type': 'delta', 'text': '第一段 **加粗** '}, _done('length', 2800)],
            [{'type': 'delta', 'text': '第二段收尾。'}, _done('stop')],
        ])
        _patch_provider(monkeypatch, prov)
        events = []
        res = chat_general(uid, '怎么安排今天的写作？', mode='chat', provider=prov, on_event=events.append)

        assert res['answer'] == '第一段 **加粗** 第二段收尾。'
        assert res['partial'] is False
        delta_text = ''.join(e.get('text', '') for e in events if e.get('type') == 'delta')
        assert delta_text == res['answer']
        assert len(prov.stream_calls) == 2
        cont_msgs = prov.stream_calls[1]
        assert cont_msgs[-2]['role'] == 'assistant' and cont_msgs[-2]['content'] == '第一段 **加粗** '
        assert cont_msgs[-1]['role'] == 'user' and '断点' in cont_msgs[-1]['content']

    def test_disconnect_mid_stream_recovers_from_breakpoint(self, test_user, monkeypatch):
        from backend.services.companion.conversation import chat_general
        uid = test_user['id']
        _enable_companion(uid)
        prov = _ScriptStreamProvider([
            [{'type': 'delta', 'text': '已经写出来的上半段，'}, RuntimeError('upstream connection reset')],
            [{'type': 'delta', 'text': '接着写出的下半段。'}, _done('stop')],
        ])
        _patch_provider(monkeypatch, prov)
        events = []
        res = chat_general(uid, '接着聊聊这件事', mode='chat', provider=prov, on_event=events.append)

        assert res['answer'] == '已经写出来的上半段，接着写出的下半段。'
        assert res['partial'] is False
        assert len(prov.stream_calls) == 2
        assert '已经写出来的上半段' in prov.stream_calls[1][-2]['content']
        delta_text = ''.join(e.get('text', '') for e in events if e.get('type') == 'delta')
        assert delta_text == res['answer']

    def test_persistent_stream_failure_keeps_partial_and_saves_both_messages(self, test_user, monkeypatch):
        from backend.services.companion.conversation import chat_general
        uid = test_user['id']
        _enable_companion(uid)
        prov = _ScriptStreamProvider([
            [{'type': 'delta', 'text': '只写到一半的 **重点** 内容'}, RuntimeError('network down')],
        ])
        _patch_provider(monkeypatch, prov)
        events = []
        res = chat_general(uid, '这是一条不能丢的提问', mode='chat', provider=prov, on_event=events.append)

        assert res['answer'] == '只写到一半的 **重点** 内容'
        assert res['partial'] is True
        assert prov.nonstream_calls == []
        msgs = list_companion_messages(res['conversation_id'])
        assert [m['role'] for m in msgs][-2:] == ['user', 'assistant']
        assert msgs[-2]['content'] == '这是一条不能丢的提问'
        assert msgs[-1]['meta']['partial'] is True

    def test_total_failure_before_tokens_still_keeps_user_message_and_emits_sse_error(
        self, client, test_user, monkeypatch
    ):
        uid = test_user['id']
        _enable_companion(uid)
        _login(client, test_user)
        prov = _ScriptStreamProvider(
            [[RuntimeError('stream connect failed')]],
            nonstream_items=[RuntimeError('nonstream failed')],
        )
        _patch_provider(monkeypatch, prov)
        resp = client.post('/api/companion/chat/stream', json={'message': '断网也要留下我的提问', 'mode': 'chat'})
        assert resp.status_code == 200
        raw = resp.get_data(as_text=True)
        assert '"type": "error"' in raw
        payload = client.get('/api/companion/general-conversation').get_json()
        assert payload['messages'][-1]['role'] == 'user'
        assert payload['messages'][-1]['content'] == '断网也要留下我的提问'

    def test_sse_delta_html_and_done_messages_render_safe_markdown(self, client, test_user, monkeypatch):
        uid = test_user['id']
        _enable_companion(uid)
        _login(client, test_user)
        md = '## 小节标题\n\n这里有 **重点** 和代码 `x=1`：\n\n- 第一项\n- 第二项\n\n<script>alert(1)</script>\n'
        prov = _ScriptStreamProvider([
            [{'type': 'delta', 'text': md[:18]}, {'type': 'delta', 'text': md[18:]}, _done()],
        ])
        _patch_provider(monkeypatch, prov)
        resp = client.post('/api/companion/chat/stream', json={'message': '给我一份清单', 'mode': 'chat'})
        assert resp.status_code == 200
        assert resp.headers.get('Cache-Control') == 'no-cache, no-transform'
        events = [
            json.loads(line[5:].strip())
            for line in resp.get_data(as_text=True).splitlines() if line.startswith('data:')
        ]
        deltas = [e for e in events if e['type'] == 'delta']
        assert deltas and all('html' in e for e in deltas)
        joined_html = ''.join(e['html'] for e in deltas)
        assert '<script>' not in joined_html
        assert all('<script>' not in e['html'] for e in deltas)
        done = next(e for e in events if e['type'] == 'done')
        assert done['result']['partial'] is False
        last = done['result']['messages'][-1]
        assert '<h2>' in last['content_html'] and '<strong>重点</strong>' in last['content_html']
        assert '<li>第一项</li>' in last['content_html'] and '<script>' not in last['content_html']
        assert done['result']['reply_html']

    def test_stream_json_envelope_reply_is_unwrapped_before_delta(self, test_user, monkeypatch):
        from backend.services.companion.conversation import chat_general
        uid = test_user['id']
        _enable_companion(uid)
        prov = _ScriptStreamProvider([
            [
                {'type': 'delta', 'text': '{"reply": "第一段 **重点**\\n'},
                {'type': 'delta', 'text': '- 第二项", "used_post_ids": []}'},
                _done(),
            ],
        ])
        _patch_provider(monkeypatch, prov)
        events = []
        res = chat_general(uid, '测试 JSON 包裹流', mode='chat', provider=prov, on_event=events.append)
        assert res['answer'] == '第一段 **重点**\n- 第二项'
        delta_text = ''.join(e.get('text', '') for e in events if e.get('type') == 'delta')
        assert delta_text == res['answer'] and 'reply' not in delta_text[:10]

    def test_long_reply_is_not_cut_at_4000_chars(self):
        from backend.services.companion.llm.understanding.chat import _chat_payload_from_raw
        long_text = '这是完整段落。' * 1200
        payload = _chat_payload_from_raw(long_text, {})
        assert len(payload['reply']) == len(long_text)
        assert payload['reply'] == long_text


class TestOpenAIStreamMetadata:
    def test_stream_reports_finish_reason_reasoning_tokens_and_stream_options_fallback(self):
        from backend.ai_services.openai_compatible import OpenAICompatibleProvider

        prov = object.__new__(OpenAICompatibleProvider)
        prov.model = 'fake-openai'
        prov.CURRENCY = 'USD'
        prov.fixed_temperature = None
        prov.COST_PER_1K_TOKENS = {}
        prov.DEFAULT_PRICING = {'input': 0.001, 'output': 0.002}

        usage = SimpleNamespace(
            prompt_tokens=10, completion_tokens=25, total_tokens=35,
            prompt_tokens_details=SimpleNamespace(cached_tokens=4),
            completion_tokens_details=SimpleNamespace(reasoning_tokens=15),
        )
        chunks = [
            SimpleNamespace(usage=None, choices=[SimpleNamespace(delta=SimpleNamespace(content='你好', tool_calls=None), finish_reason=None)]),
            SimpleNamespace(usage=usage, choices=[SimpleNamespace(delta=SimpleNamespace(content=None, tool_calls=None), finish_reason='length')]),
        ]

        class _Completions:
            def __init__(self):
                self.calls = []

            def create(self, **kwargs):
                self.calls.append(kwargs)
                if kwargs.get('stream_options') and len(self.calls) == 1:
                    raise RuntimeError('Invalid parameter: stream_options is not supported')
                return iter(chunks)

        comp = _Completions()
        prov.client = SimpleNamespace(chat=SimpleNamespace(completions=comp))
        events = list(prov.chat_messages_stream([{'role': 'user', 'content': 'hi'}], thinking_level='off'))
        assert len(comp.calls) == 2 and 'stream_options' not in comp.calls[1]
        done = events[-1]
        assert done['type'] == 'done' and done['finish_reason'] == 'length'
        assert done['usage']['reasoning_tokens'] == 15 and done['usage']['cached_tokens'] == 4


class TestThinkingBudgetEmptyReplyRecovery:
    def test_ark_thinking_extra_body_mapping_for_kimi_and_deepseek(self):
        from backend.ai_services.openai_compatible import OpenAICompatibleProvider

        for model in ('kimi-k3-2-flash-261221', 'deepseek-v4-flash'):
            prov = object.__new__(OpenAICompatibleProvider)
            prov.BASE_URL = 'https://ark.cn-beijing.volces.com/api/v3'
            prov.model = model
            assert prov._thinking_extra_body('default') is None
            assert prov._thinking_extra_body('off') == {'thinking': {'type': 'disabled'}}
            assert prov._thinking_extra_body('low') == {
                'thinking': {'type': 'enabled'}, 'reasoning_effort': 'low'}
            assert prov._thinking_extra_body('high') == {
                'thinking': {'type': 'enabled'}, 'reasoning_effort': 'high'}
            assert prov._thinking_extra_body('max') == {
                'thinking': {'type': 'enabled'}, 'reasoning_effort': 'high'}

    def test_stream_empty_length_from_reasoning_recovers_with_thinking_off(self, test_user, monkeypatch):
        from backend.services.companion.llm.understanding.chat import _run_stream_completion
        uid = test_user['id']
        _enable_companion(uid)
        update_companion_settings(uid, chat_thinking_level='high')

        class _ReasonBurnProvider:
            SUPPORTS_CHAT_TOOLS = False
            model = 'kimi-fake'

            def __init__(self):
                self.stream_kwargs = []

            def chat_messages_stream(self, messages, **kwargs):
                self.stream_kwargs.append((list(messages), kwargs))
                if len(self.stream_kwargs) == 1:
                    # 模拟 3600 token 全部被 reasoning 消耗，正文 0 字且 finish_reason=length
                    yield _done('length', 3600)
                else:
                    yield {'type': 'delta', 'text': '直接给出的完整回答正文。'}
                    yield _done('stop')

            def chat_messages(self, messages, **kwargs):
                raise AssertionError('流式恢复成功时不应再走非流式重试')

        prov = _ReasonBurnProvider()
        results = []
        events = []
        payload, usage = _run_stream_completion(
            prov, [{'role': 'user', 'content': '给我建议'}], 0.8, 3600, 'high',
            {}, results, on_delta=lambda t: events.append(t), on_status=events.append,
        )
        assert payload['reply'] == '直接给出的完整回答正文。'
        assert payload['partial'] is False
        assert ''.join(e for e in events if isinstance(e, str)) == payload['reply']
        assert len(prov.stream_kwargs) == 2
        second_msgs, second_kwargs = prov.stream_kwargs[1]
        assert second_kwargs['thinking_level'] == 'off'
        assert second_kwargs['max_tokens'] >= 4096
        assert '正式回答正文' in second_msgs[-1]['content']

    def test_tool_loop_empty_length_retries_with_thinking_off(self, test_user):
        from backend.services.companion.llm.understanding.chat import generate_deep_chat_response

        class _ToolEmptyLengthProvider:
            SUPPORTS_CHAT_TOOLS = True
            model = 'kimi-fake'

            def __init__(self):
                self.calls = []

            def chat_messages(self, messages, **kwargs):
                self.calls.append((list(messages), kwargs))
                if len(self.calls) == 1:
                    return {'text': '', 'finish_reason': 'length', 'reasoning_content': '长思考', 'tokens_used': 3600}
                return {'text': '工具循环里恢复出的完整回答。', 'finish_reason': 'stop', 'tokens_used': 200}

        prov = _ToolEmptyLengthProvider()
        payload, _ = generate_deep_chat_response(
            1, {
                'current_message': '帮我看看',
                'text': '<context>背景</context>',
                'tool_executor': lambda name, args: ('{}', None),
                'tool_specs': [],
                'thinking_override': 'high',
            },
            mode='chat', provider=prov,
        )
        assert payload['reply'] == '工具循环里恢复出的完整回答。'
        assert len(prov.calls) == 2
        assert prov.calls[0][1]['thinking_level'] == 'high'
        assert prov.calls[1][1]['thinking_level'] == 'off'
        assert prov.calls[1][1]['max_tokens'] >= 4096

    def test_nonstream_response_second_attempt_turns_thinking_off(self):
        from backend.services.companion.llm.understanding.chat import generate_deep_chat_response

        class _EmptyStopProvider:
            SUPPORTS_CHAT_TOOLS = False
            model = 'fake'

            def __init__(self):
                self.kwargs = []

            def chat_messages(self, messages, **kwargs):
                self.kwargs.append(kwargs)
                if len(self.kwargs) == 1:
                    return {'text': '', 'finish_reason': 'stop', 'tokens_used': 900}
                return {'text': '第二次成功给出正文。', 'finish_reason': 'stop', 'tokens_used': 100}

        prov = _EmptyStopProvider()
        payload, _ = generate_deep_chat_response(
            1, {'current_message': '你好', 'text': '背景', 'thinking_override': 'low'},
            mode='chat', provider=prov,
        )
        assert payload['reply'] == '第二次成功给出正文。'
        assert prov.kwargs[0]['thinking_level'] == 'low'
        assert prov.kwargs[1]['thinking_level'] == 'off'
        assert prov.kwargs[1]['max_tokens'] >= 4096


class TestThinkingTokenBudgetFloors:
    def test_high_and_low_thinking_have_separate_reasoning_headroom(self):
        from backend.services.companion.llm.understanding.chat import _prepare_deep_chat_request

        class _P:
            model = 'fake'
            def chat_messages(self, messages, **kwargs):
                return {'text': 'ok'}

        prov = _P()
        hi = _prepare_deep_chat_request(
            1, {'current_message': '聊聊', 'text': '背景', 'thinking_override': 'high'},
            mode='chat', provider=prov)
        assert hi['thinking_level'] == 'high' and hi['max_tokens'] >= 8192

        hi_long = _prepare_deep_chat_request(
            1, {'current_message': '请详细展开制定一份完整方案', 'text': '背景', 'thinking_override': 'high'},
            mode='chat', provider=prov)
        assert hi_long['max_tokens'] >= 12288

        off = _prepare_deep_chat_request(
            1, {'current_message': '哈哈懂了', 'text': '背景', 'thinking_override': 'off'},
            mode='chat', provider=prov)
        assert off['thinking_level'] == 'off' and off['max_tokens'] == 2800


class TestPartialLengthContinuation:
    def test_partial_length_continuation_uses_off_thinking_and_completes(self):
        from backend.services.companion.llm.understanding.chat import _run_stream_completion

        class _PartialCutProvider:
            def __init__(self):
                self.kwargs_list = []

            def chat_messages_stream(self, messages, **kwargs):
                self.kwargs_list.append(kwargs)
                if len(self.kwargs_list) == 1:
                    yield {'type': 'delta', 'text': '前半段已经写出的内容，'}
                    yield _done('length', 120)
                else:
                    yield {'type': 'delta', 'text': '后半段顺利收尾。'}
                    yield _done('stop', 40)

        prov = _PartialCutProvider()
        events = []
        payload, _ = _run_stream_completion(
            prov, [{'role': 'user', 'content': '写一段说明'}], 0.8, 120, 'high',
            {}, [], on_delta=events.append,
        )
        assert payload['reply'] == '前半段已经写出的内容，后半段顺利收尾。'
        assert payload['partial'] is False
        assert len(prov.kwargs_list) == 2
        assert prov.kwargs_list[1]['thinking_level'] == 'off'
        assert prov.kwargs_list[1]['max_tokens'] >= 4096
        assert ''.join(events) == payload['reply']

    def test_persistent_length_after_continuations_marks_partial_true(self):
        from backend.services.companion.llm.understanding.chat import _run_stream_completion

        class _AlwaysLengthProvider:
            def chat_messages_stream(self, messages, **kwargs):
                yield {'type': 'delta', 'text': '一段内容'}
                yield _done('length', 120)

        payload, _ = _run_stream_completion(
            _AlwaysLengthProvider(), [{'role': 'user', 'content': '写'}],
            0.8, 120, 'high', {}, [], on_delta=None,
        )
        assert payload['partial'] is True
        assert payload['reply']


class TestTemperatureByThinkingMode:
    def test_kimi_ark_temperature_0_6_for_off_and_1_for_on_cached_separately(self):
        from backend.ai_services import openai_compatible
        from backend.ai_services.openai_compatible import OpenAICompatibleProvider

        with openai_compatible._SHARED_CLIENTS_LOCK:
            openai_compatible._TEMPERATURE_FIXED_MODELS.clear()
            openai_compatible._TEMPERATURE_REQUIRED_BY_MODE.clear()

        prov = object.__new__(OpenAICompatibleProvider)
        prov.BASE_URL = 'https://ark.cn-beijing.volces.com/api/v3'
        prov.model = 'kimi-k3-2-flash-261221'
        prov.fixed_temperature = None

        class _KimiTempCompletions:
            def __init__(self):
                self.calls = []

            def create(self, **kwargs):
                self.calls.append(kwargs)
                disabled = prov._thinking_disabled_in(kwargs)
                req = 0.6 if disabled else 1.0
                if abs(float(kwargs.get('temperature')) - req) > 1e-9:
                    raise ValueError(
                        f"Error code: 400 - {{'error': {{'code': 'InvalidParameter', "
                        f"'message': '`temperature` only {req:g} is allowed for this model'}}}}"
                    )
                msg = SimpleNamespace(content='ok', tool_calls=None, reasoning_content=None)
                usage = SimpleNamespace(
                    prompt_tokens=5, completion_tokens=5, total_tokens=10,
                    prompt_tokens_details=None, completion_tokens_details=None,
                )
                return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason='stop')], usage=usage)

        comp = _KimiTempCompletions()
        prov.client = SimpleNamespace(chat=SimpleNamespace(completions=comp))

        r_off = prov.chat_messages([{'role': 'user', 'content': 'hi'}], temperature=0.8, thinking_level='off')
        assert r_off['text'] == 'ok'
        r_off2 = prov.chat_messages([{'role': 'user', 'content': 'hi'}], temperature=0.8, thinking_level='off')
        assert r_off2['text'] == 'ok'
        r_on = prov.chat_messages([{'role': 'user', 'content': 'hi'}], temperature=0.8, thinking_level='high')
        assert r_on['text'] == 'ok'
        r_on2 = prov.chat_messages([{'role': 'user', 'content': 'hi'}], temperature=0.8, thinking_level='high')
        assert r_on2['text'] == 'ok'

        sent_temps = [c['temperature'] for c in comp.calls]
        assert sent_temps == [0.8, 0.6, 0.6, 0.8, 1.0, 1.0], sent_temps
        assert prov.fixed_temperature is None
        with openai_compatible._SHARED_CLIENTS_LOCK:
            openai_compatible._TEMPERATURE_FIXED_MODELS.clear()
            openai_compatible._TEMPERATURE_REQUIRED_BY_MODE.clear()


class TestMultiRoundToolLoopBeforeStream:
    def test_sequential_tools_finish_all_steps_before_final_answer(self, test_user, monkeypatch):
        from backend.services.companion.conversation import chat_general

        calls_made = []

        class _SequentialToolProvider:
            SUPPORTS_CHAT_TOOLS = True
            model = 'seq-tools'

            def __init__(self):
                self.tool_round = 0
                self.stream_kwargs = []

            def chat_messages(self, messages, **kwargs):
                self.tool_round += 1
                if self.tool_round == 1:
                    return {'text': '', 'tool_calls': [{
                        'id': 'r0', 'type': 'function',
                        'function': {'name': 'search_records', 'arguments': '{"query":"年终"}'},
                    }], 'tokens_used': 10}
                if self.tool_round == 2:
                    # 模拟第 1 轮查完索引后第 2 轮还要读全文/写草稿（旧代码这里会掐断工具循环）
                    return {'text': '', 'tool_calls': [{
                        'id': 'r1', 'type': 'function',
                        'function': {'name': 'create_draft', 'arguments': '{"title":"草稿标题","content":"正文"}'},
                    }], 'tokens_used': 10}
                return {'text': '已经整理好年终草稿并放到草稿箱了，你可以去检查发布。', 'finish_reason': 'stop', 'tokens_used': 20}

            def chat_messages_stream(self, messages, **kwargs):
                self.stream_kwargs.append(kwargs)
                yield {'type': 'delta', 'text': '不该在工具未完成时提前流式'}
                yield _done()

        prov = _SequentialToolProvider()

        def fake_executor(name, args):
            calls_made.append(name)
            return json.dumps({'ok': True, 'id': 99, 'title': '草稿标题'}), {'action': 'draft' if name == 'create_draft' else 'search', 'content': 'x'}

        monkeypatch.setattr('backend.services.companion.llm.understanding.chat._provider', lambda u, p=None: prov)
        monkeypatch.setattr('backend.services.agent.models.resolve_role_provider', lambda u, role, provider=None: prov)
        # run_deep_chat 在函数内 import build_agent_tool_executor，patch 源头模块
        import backend.services.agent.tools as tools_mod
        monkeypatch.setattr(tools_mod, 'build_agent_tool_executor', lambda *a, **k: fake_executor)
        monkeypatch.setattr(tools_mod, 'tool_specs_for_turn', lambda *a, **k: [
            {'type': 'function', 'function': {'name': 'search_records', 'parameters': {'type': 'object'}}},
            {'type': 'function', 'function': {'name': 'create_draft', 'parameters': {'type': 'object'}}},
        ])

        uid = test_user['id']
        _enable_companion(uid)
        res = chat_general(uid, '帮我根据过去的记录写一份年终总结草稿', mode='chat', provider=prov, on_event=lambda e: None)
        assert calls_made == ['search_records', 'create_draft']
        assert prov.stream_kwargs == []
        assert res['answer'] == '已经整理好年终草稿并放到草稿箱了，你可以去检查发布。'

    def test_final_stream_after_tool_budget_passes_tool_choice_none(self, test_user):
        from backend.services.companion.llm.understanding.chat import _run_tool_chat_loop

        class _EndlessToolProvider:
            SUPPORTS_CHAT_TOOLS = True

            def __init__(self):
                self.stream_kwargs = None

            def chat_messages(self, messages, **kwargs):
                i = len(kwargs.get('tools') or [])
                return {'text': '', 'tool_calls': [{
                    'id': f'call_{i}_{len(messages)}', 'type': 'function',
                    'function': {'name': 'search_records', 'arguments': json.dumps({'query': str(len(messages))})},
                }], 'tokens_used': 5}

            def chat_messages_stream(self, messages, **kwargs):
                self.stream_kwargs = kwargs
                yield {'type': 'delta', 'text': '查完了，下面是总结。'}
                yield _done()

        prov = _EndlessToolProvider()
        payload, _ = _run_tool_chat_loop(
            prov, [{'role': 'system', 'content': 'sys'}, {'role': 'user', 'content': '查一下'}],
            'sys', 0.8, 2000, 'low',
            lambda name, args: ('{"ok": true}', None), {}, max_rounds=2,
            on_delta=lambda t: None, on_event=None,
        )
        assert payload['reply'] == '查完了，下面是总结。'
        assert prov.stream_kwargs.get('tool_choice') == 'none'
        assert prov.stream_kwargs.get('tools')
