"""端到端：Markdown 与富文本模式下内置 AI 写作助手按钮的正文读取与结果写入（P1-3）。"""
import json
import time
import uuid

import pytest

from .harness import login

pytestmark = pytest.mark.e2e


_FETCH_STUB_JS = r"""
(function () {
    window.__aiCalls = [];
    window.confirm = function () { return true; };
    window.showAppConfirm = function () { return Promise.resolve(true); };
    if (!window.__origFetchForAiTest) {
        window.__origFetchForAiTest = window.fetch.bind(window);
    }
    window.fetch = function (url, opts) {
        var urlStr = String(url || '');
        var isAi = urlStr.indexOf('/api/agent/copilot') !== -1 ||
                   urlStr.indexOf('/admin/ai/organize-content') !== -1 ||
                   urlStr.indexOf('/admin/ai/generate-') !== -1;
        if (isAi) {
            var body = {};
            try { body = JSON.parse((opts && opts.body) || '{}'); } catch (e) { body = {raw: (opts && opts.body)}; }
            window.__aiCalls.push({url: urlStr, body: body});
            var preset = body.preset || 'organize';
            var data = {
                success: true,
                reply: '副驾驶回复内容',
                result_text: '副驾驶生成的Markdown文本段落，供测试预览与插入使用。',
                result_html: '<p>副驾驶生成的富文本段落</p>',
                suggested_title: 'AI 建议的新标题',
                tags: ['标签甲', '标签乙'],
                suggestion: {title: '整理后的标题', tags: ['标签甲'], summary: '整理摘要', category: null, source: 'agent'}
            };
            return Promise.resolve(new Response(JSON.stringify(data), {
                status: 200,
                headers: {'Content-Type': 'application/json'}
            }));
        }
        return window.__origFetchForAiTest(url, opts);
    };
    return true;
})()
"""


def test_markdown_mode_all_six_ai_buttons_and_insert_use_markdown_textarea(page, seed):
    login(page, seed['admin_username'], seed['admin_password'])
    page.goto('/admin/new')
    page.wait_for('!!window.quill && typeof window.getEditorContent === "function" && !!window.EditorCopilot')
    # 清空本地草稿避免草稿恢复横幅干扰，重新打开干净的新建页
    page.eval('localStorage.clear(); true')
    page.goto('/admin/new')
    page.wait_for('!!window.quill && typeof window.getEditorContent === "function" && !!window.EditorCopilot')

    assert page.eval(_FETCH_STUB_JS) is True

    # 空内容下切到 Markdown（不会弹格式转换 confirm）
    page.select_value('#contentFormat', 'markdown')
    page.wait_for(
        "document.getElementById('contentFormat').value === 'markdown' && "
        "document.getElementById('content').style.display === 'block'"
    )

    marker = f'mdunique{uuid.uuid4().hex[:8]}'
    md_text = (
        f'## 二级标题 {marker}\n\n'
        '这是一段用于测试 Markdown 模式下 AI 功能的正文内容，长度超过一百个字，'
        '确保生成标签的五十字符门槛和重组全文的五十字符门槛都能正常通过，不应该再误报内容太少。'
    )
    page.set_value('#title', f'Markdown AI 测试标题 {marker}')
    page.set_value('#content', md_text)

    snap = page.eval('window.getEditorContent()')
    assert snap['content_format'] == 'markdown'
    assert marker in snap['text']

    # 展开 AI 面板（确保可见），依次点击 6 个内置 AI 按钮
    page.eval("""
        (function() {
            const det = document.querySelector('details.editor-more-settings');
            if (det) det.open = true;
            document.querySelectorAll('.assist-panel').forEach(p => { p.hidden = false; });
            return true;
        })()
    """)
    for btn_id in (
        'aiTitleAssistBtn',
        'aiTagAssistBtn',
        'aiSummaryAssistBtn',
        'aiContinueAssistBtn',
        'aiRestructureBtn',
        'aiOrganizeBtn',
    ):
        page.click(f'#{btn_id}')

    page.wait_for('window.__aiCalls.length >= 6', timeout=15)
    time.sleep(0.8)

    calls = page.eval('window.__aiCalls')
    presets = [c['body'].get('preset') for c in calls if c['url'].endswith('/api/agent/copilot')]
    assert set(presets) >= {'title', 'tags', 'summary', 'continue', 'restructure', 'organize'}, presets

    for call in calls:
        assert call['body'].get('content_format') == 'markdown', call
        assert marker in call['body'].get('content', ''), f"请求未携带 Markdown 正文: {call}"

    statuses = page.eval("""
        [document.getElementById('aiToolsStatus'), document.getElementById('aiOrganizeStatus')]
            .filter(Boolean).map(el => el.innerText || '')
    """)
    joined_status = ' | '.join(statuses)
    for bad_phrase in ('请先输入文章内容', '内容太少', '先写一点开头'):
        assert bad_phrase not in joined_status, f'出现误判提示 {bad_phrase}: {joined_status}'

    # 「插入摘要到正文开头」必须写进 Markdown textarea，而不是隐藏的 Quill
    quill_text_before = page.eval('window.quill.getText().trim()')
    page.click('#applyGeneratedSummary')
    page.wait_for(
        "document.getElementById('content').value.includes('副驾驶生成的Markdown文本段落')",
        timeout=5,
    )
    after_md = page.eval("document.getElementById('content').value")
    assert marker in after_md
    assert page.eval('window.quill.getText().trim()') == quill_text_before, '插入操作误写进了隐藏的 Quill'


def test_rich_text_mode_ai_buttons_still_work(page, seed):
    login(page, seed['admin_username'], seed['admin_password'])
    page.goto('/admin/new')
    page.wait_for('!!window.quill && typeof window.getEditorContent === "function"')
    page.eval('localStorage.clear(); true')
    page.goto('/admin/new')
    page.wait_for('!!window.quill && typeof window.getEditorContent === "function" && !!window.EditorCopilot')

    assert page.eval(_FETCH_STUB_JS) is True
    marker = f'htmlrich{uuid.uuid4().hex[:8]}'
    rich_text = (
        f'富文本正文标记 {marker}。'
        '这是一段足够长的富文本测试内容，用来验证富文本可视化模式下标签、标题和摘要按钮依然正常读取 Quill 正文，'
        '不会受到统一正文读取函数改造的影响。'
    )
    page.set_value('#title', f'富文本测试标题 {marker}')
    page.eval(f"window.quill.setText({json.dumps(rich_text)}); true")

    for btn_id in ('aiTagAssistBtn', 'aiTitleAssistBtn'):
        page.click(f'#{btn_id}')

    page.wait_for('window.__aiCalls.length >= 2', timeout=15)
    time.sleep(0.4)
    calls = page.eval('window.__aiCalls')
    presets = {c['body'].get('preset') for c in calls}
    assert {'tags', 'title'} <= presets, presets
    for call in calls:
        assert call['body'].get('content_format') == 'html'
        assert marker in call['body'].get('content', '')
