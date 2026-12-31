"""编辑器统一 Agent 副驾驶（第三梯队 9）与 copilot 内看图测试。"""

import json
import uuid
from pathlib import Path

from PIL import Image

from backend.config import BASE_DIR
from backend.models import create_post, get_db_context, set_post_tags, update_companion_settings


class _ScriptCopilotProvider:
    SUPPORTS_CHAT_TOOLS = True
    model = 'fake-copilot'

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def chat_messages(self, messages, **kwargs):
        self.calls.append(list(messages))
        item = self.script.pop(0) if self.script else {'text': '处理好了。', 'tool_calls': []}
        return item


def _tc(tc_id, name, args):
    return {
        'id': tc_id, 'type': 'function',
        'function': {'name': name, 'arguments': json.dumps(args, ensure_ascii=False)},
    }


def _login(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user['id']
        sess['username'] = user['username']


class TestEditorCopilotBackend:
    def test_organize_proposal_uses_tools_without_touching_db(self, test_user):
        from backend.services.agent.copilot import run_editor_copilot
        from backend.models import create_category

        uid = test_user['id']
        cat_id = create_category('效率方法论')
        set_post_tags(create_post('旧标签文章', '<p>GTD 任务管理</p>', True, None, uid), ['效率', 'GTD'])

        prov = _ScriptCopilotProvider([
            {'text': '', 'tool_calls': [_tc('c1', 'list_tags', {})], 'tokens_used': 20},
            {'text': '', 'tool_calls': [_tc('c2', 'propose_draft_metadata', {
                'title': '用 GTD 清空大脑 inbox', 'summary': '把杂事收集到收集篮再统一整理，减轻大脑负担。',
                'tags': ['效率', 'GTD', '个人管理'], 'category_id': cat_id, 'content_type': 'knowledge',
            })], 'tokens_used': 30},
            {'text': '按你已有的「效率」标签体系整理了，确认后可一键应用。', 'tool_calls': [], 'tokens_used': 25},
        ])
        body = '今天想聊聊 GTD 工作法，把所有临时冒出来的事都记到本子上。'
        res = run_editor_copilot(
            uid, surface='blog_quill', preset='organize', title='随手记', content=f'<p>{body}</p>',
            content_format='html', categories=[{'id': cat_id, 'name': '效率方法论'}], provider=prov,
        )
        assert res['success'] is True
        sug = res['suggestion']
        assert sug['title'] == '用 GTD 清空大脑 inbox' and sug['source'] == 'agent'
        assert '效率' in sug['tags'] and sug['category']['id'] == cat_id
        assert len(res['tool_trace']) == 2
        assert any('标签' in t['summary'] or '建议' in t['summary'] for t in res['tool_trace'])

        with get_db_context() as conn:
            run = conn.execute(
                "SELECT run_type, status FROM agent_runs WHERE run_type = 'editor_copilot' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        assert run and run['status'] == 'ok'

    def test_freeform_search_then_edit_proposal_sanitized_html(self, test_user):
        from backend.services.agent.copilot import run_editor_copilot

        uid = test_user['id']
        old_pid = create_post('知识库重构原则', '<p>我们坚持原始数据永不覆盖，AI 整理只写新版本。</p>', True, None, uid)
        prov = _ScriptCopilotProvider([
            {'text': '', 'tool_calls': [_tc('c1', 'search_records', {'query': '原始数据 永不覆盖'})], 'tokens_used': 20},
            {'text': '', 'tool_calls': [_tc('c2', 'propose_draft_edit', {
                'mode': 'append',
                'content': '<p>这和之前定的原则一脉相承：原文永远不改写。</p><script>alert(1)</script>',
                'note': '补充旧原则衔接段',
            })], 'tokens_used': 40},
            {'text': f'查到了你写的《知识库重构原则》（/post/{old_pid}），衔接段已备好，点应用加到文末。', 'tool_calls': [], 'tokens_used': 30},
        ])
        res = run_editor_copilot(
            uid, surface='blog_quill', preset='chat', prompt='参考我以前的数据原则补一句到末尾',
            title='新笔记', content='<p>今天继续聊知识库设计。</p>', content_format='html', provider=prov,
        )
        ep = res['edit_proposal']
        assert ep and ep['mode'] == 'append'
        assert '原文永远不改写' in res['result_html']
        assert '<script' not in res['result_html'].lower()
        assert any(m['id'] == old_pid for m in res['recommendations'])
        assert any(t['name'] == 'search_records' for t in res['tool_trace'])

        # 数据库里的草稿内容没有被服务端偷偷改掉
        with get_db_context() as conn:
            rows = conn.execute("SELECT COUNT(*) AS c FROM posts WHERE title = '新笔记'").fetchone()
        assert rows['c'] == 0

    def test_non_tool_provider_fallback_produces_applyable_edit(self, test_user):
        from backend.services.agent.copilot import run_editor_copilot

        class _PlainTextProvider:
            model = 'plain-text'

            def generate_text(self, prompt, **kwargs):
                return {'text': '这是直接生成的续写内容，用来验证没有工具调用时也能落到可应用提案。', 'tokens_used': 15}

        res = run_editor_copilot(
            test_user['id'], surface='blog_quill', preset='continue', title='随笔', content='<p>开头一句话。</p>',
            provider=_PlainTextProvider(),
        )
        assert res['success'] and res['result_text']
        assert res['edit_proposal'] and res['edit_mode'] == 'append'
        assert '<p>' in res['result_html']

    def test_route_auth_validation_and_xss_safe_response(self, client, test_user, monkeypatch):
        from backend.services.agent import copilot as cp_mod

        anon = client.post('/api/agent/copilot', json={'preset': 'title', 'content': 'abc'})
        assert anon.status_code in (302, 401)

        _login(client, test_user)
        bad1 = client.post('/api/agent/copilot', json={'preset': 'chat', 'prompt': '   '})
        assert bad1.status_code == 400
        bad2 = client.post('/api/agent/copilot', json={'surface': 'evil', 'preset': 'title', 'content': 'abc'})
        assert bad2.status_code == 400

        prov = _ScriptCopilotProvider([
            {'text': '', 'tool_calls': [_tc('k1', 'propose_draft_edit', {
                'mode': 'replace_selection', 'content': '<p onclick="steal()">选中段新说法</p>',
            })], 'tokens_used': 10},
            {'text': '选区润色已备好，替换后还能撤销。', 'tool_calls': [], 'tokens_used': 10},
        ])
        monkeypatch.setattr(cp_mod, 'resolve_role_provider', lambda u, role='chat', provider=None: prov)
        ok = client.post('/api/agent/copilot', json={
            'surface': 'knowledge_blocknote', 'preset': 'polish', 'prompt': '润色选中这段',
            'title': 'KB 标题', 'content': '原文段落', 'selection_text': '选中段落', 'content_format': 'markdown',
        })
        assert ok.status_code == 200, ok.get_data(as_text=True)
        body = ok.get_json()
        assert body['success'] and '选中段新说法' in body['result_text']
        assert body['edit_mode'] == 'replace_selection'

    def test_copilot_look_at_draft_images_injects_base64_to_model_only(self, test_user, monkeypatch):
        from backend.services.agent.copilot import run_editor_copilot

        uploads = Path(BASE_DIR) / 'static' / 'uploads'
        path = uploads / f'pytest_cp_vis_{uuid.uuid4().hex}.png'
        Image.new('RGB', (600, 400), (220, 50, 50)).save(path, format='PNG')
        url = f'/static/uploads/{path.name}'
        uid = test_user['id']
        update_companion_settings(uid, enabled=True, vision_enabled='on')

        class _DraftVisionProv:
            SUPPORTS_CHAT_TOOLS = True
            model = 'qwen-vl-max'

            def __init__(self):
                self.round = 0
                self.saw_image = False

            def chat_messages(self, messages, **kwargs):
                self.round += 1
                if self.round == 1:
                    return {'text': '', 'tool_calls': [_tc('v1', 'look_at_images', {'source_type': 'draft'})], 'tokens_used': 10}
                for m in messages:
                    c = m.get('content')
                    if isinstance(c, list) and any(p.get('type') == 'image_url' for p in c if isinstance(p, dict)):
                        self.saw_image = True
                return {'text': '截图里写的数字是 42。', 'tokens_used': 20}

        try:
            prov = _DraftVisionProv()
            res = run_editor_copilot(
                uid, surface='blog_quill', preset='chat',
                prompt='帮我看看当前草稿里这张截图上的数字是多少', title='截图笔记',
                content=f'<p>这是截图：</p><img src="{url}" alt="数字截图">', content_format='html', provider=prov,
            )
            assert prov.saw_image is True and res['vision_used'] is True
            assert res['reply'] == '截图里写的数字是 42。'

            from backend.models.agent_platform import list_agent_runs
            runs = list_agent_runs(uid, run_type='editor_copilot', limit=1)
            blob = json.dumps(runs[0] if runs else {}, ensure_ascii=False)
            assert 'base64' not in blob
        finally:
            path.unlink(missing_ok=True)


class TestCopilotMarkdownAndCompleteness:
    def test_reply_markdown_html_and_over_6000_chars_not_cut(self, test_user):
        from backend.services.agent.copilot import run_editor_copilot
        uid = test_user['id']
        long_reply = '## 分析\n\n- **重点** 建议\n\n' + ('完整内容。' * 1500) + '\n\n<script>alert(1)</script>'
        prov = _ScriptCopilotProvider([{'text': long_reply, 'finish_reason': 'stop', 'tokens_used': 50}])
        res = run_editor_copilot(
            uid, surface='knowledge_blocknote', preset='chat', prompt='给个详细分析',
            title='草稿', content='正文', content_format='markdown', provider=prov,
        )
        assert len(res['reply']) > 6000 and res['reply'].endswith('<script>alert(1)</script>')
        assert '<h2>分析</h2>' in res['reply_html'] and '<strong>重点</strong>' in res['reply_html']
        assert '<script>' not in res['reply_html']

    def test_chat_finish_reason_length_continues_and_proposal_over_30k_not_sliced(self, test_user):
        from backend.services.agent.copilot import run_editor_copilot
        uid = test_user['id']
        prov = _ScriptCopilotProvider([
            {'text': '## 大纲\n\n第一部分，', 'finish_reason': 'length', 'tokens_used': 20},
            {'text': '第二部分收尾。', 'finish_reason': 'stop', 'tokens_used': 20},
        ])
        res = run_editor_copilot(
            uid, surface='knowledge_blocknote', preset='outline', prompt='列大纲',
            title='草稿', content='正文', content_format='markdown', provider=prov,
        )
        assert res['reply'] == '## 大纲\n\n第一部分，第二部分收尾。'
        assert '<h2>大纲</h2>' in res['reply_html']

        body_md = '段落内容\n' * 8000
        prov2 = _ScriptCopilotProvider([
            {'text': '', 'tool_calls': [_tc('e1', 'propose_draft_edit', {
                'mode': 'replace_body', 'content': body_md, 'note': '整篇替换',
            })], 'tokens_used': 20},
            {'text': '已准备好完整替换方案。', 'finish_reason': 'stop', 'tokens_used': 10},
        ])
        res2 = run_editor_copilot(
            uid, surface='knowledge_blocknote', preset='restructure', prompt='整理全文',
            title='草稿', content='旧正文', content_format='markdown', provider=prov2,
        )
        assert res2['edit_proposal']['content'] == body_md.strip()
        assert '<p>' in res2['preview_html'] and res2['result_html'] == ''
