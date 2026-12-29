"""端到端：BlockNote 初始化契约、AI 面板挂载、真实防抖自动保存与图片上传渲染链路。

由原根目录手动 BlockNote 冒烟脚本中未被 pytest 收集的检查收编而来，
在 CI 的 e2e job 中与现有浏览器用例一起自动执行。
"""

import json
import uuid

import pytest

from .harness import login

pytestmark = pytest.mark.e2e


def test_editor_init_ai_panel_and_debounced_autosave(page, seed, frontend_built):
    if not frontend_built:
        pytest.skip('Vite frontend build is missing; run npm run build in frontend/')
    login(page, seed['admin_username'], seed['admin_password'])

    doc_id = seed['kb_doc_id']
    page.goto(f'/knowledge/doc/{doc_id}/edit')
    page.wait_for('!!window.__KB_EDITOR_INSTANCE__ && !!window.__KB_EDITOR_INIT__')
    page.wait_for('!!document.querySelector(\'#kb-editor-root [contenteditable="true"]\')')

    init_info = page.eval(
        """({
            hasToken: !!(window.__KB_EDITOR_INIT__ && window.__KB_EDITOR_INIT__.csrfToken),
            uploadUrl: window.__KB_EDITOR_INIT__ && window.__KB_EDITOR_INIT__.uploadImageUrl,
            saveUrl: window.__KB_EDITOR_INIT__ && window.__KB_EDITOR_INIT__.saveUrl
        })"""
    )
    assert init_info['hasToken'] and init_info['uploadUrl'] and init_info['saveUrl']

    # AI 副驾驶底部面板挂载，右侧固定 3 个标签页
    page.wait_for('!!document.querySelector(\'.kb-ai-bottom-panel .kb-ai-panel\')')
    assert page.eval(
        'document.querySelector(".kb-ai-bottom-panel .kb-ai-panel h4").textContent.trim()'
    ) == 'AI 写作副驾驶'
    tab_text = page.eval(
        'Array.from(document.querySelectorAll(".kb-panel-tabs button"))'
        '.map(b => b.textContent.trim()).join(",")'
    )
    assert tab_text == '大纲,信息,相关'

    # 编辑器真实内容变更 -> 防抖自动保存 -> 服务端草稿包含新增内容
    marker = f'e2e-editor-autosave-{uuid.uuid4().hex[:8]}'
    inserted = page.eval(
        """
        (async function(marker) {
            const editor = window.__KB_EDITOR_INSTANCE__;
            await editor.insertBlocks(
                [{ type: 'paragraph', content: marker }],
                editor.document[editor.document.length - 1],
                'after'
            );
            return true;
        })(%s)
        """ % json.dumps(marker),
        await_promise=True,
    )
    assert inserted is True

    draft_saved = page.wait_for_async(
        """
        (async function() {
            const res = await fetch('/knowledge/doc/%d/draft', {
                credentials: 'same-origin', cache: 'no-store'
            });
            if (!res.ok) return false;
            const data = await res.json();
            return !!(data.success && data.draft &&
                      (data.draft.content || '').includes(%s));
        })()
        """ % (int(doc_id), json.dumps(marker)),
        timeout=20,
    )
    assert draft_saved


def test_image_upload_insert_save_and_detail_render(page, seed, frontend_built):
    if not frontend_built:
        pytest.skip('Vite frontend build is missing; run npm run build in frontend/')
    login(page, seed['admin_username'], seed['admin_password'])

    token = uuid.uuid4().hex[:8]
    title = f'E2E 带图知识库文档 {token}'

    page.goto('/knowledge/doc/new')
    page.wait_for('!!window.__KB_EDITOR_INSTANCE__ && !!window.__KB_EDITOR_INIT__.csrfToken')

    uploaded = page.eval(
        """
        (async function() {
            const canvas = document.createElement('canvas');
            canvas.width = 40;
            canvas.height = 30;
            const ctx = canvas.getContext('2d');
            ctx.fillStyle = '#336699';
            ctx.fillRect(0, 0, 40, 30);
            const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
            const fd = new FormData();
            fd.append('file', new File([blob], 'e2e-upload.png', { type: 'image/png' }));
            const res = await fetch(window.__KB_EDITOR_INIT__.uploadImageUrl, {
                method: 'POST',
                headers: { 'X-CSRFToken': window.__KB_EDITOR_INIT__.csrfToken },
                body: fd
            });
            const text = await res.text();
            let body = null;
            try { body = JSON.parse(text); } catch (e) { body = text; }
            return { status: res.status, body: body };
        })()
        """,
        await_promise=True,
    )
    assert uploaded['status'] == 200, uploaded
    assert uploaded['body'].get('success') and uploaded['body'].get('url'), uploaded
    image_url = uploaded['body']['url']

    # 浏览器实际请求并解码图片像素，确认上传文件与静态服务可用
    decoded = page.eval(
        """
        (async function(url) {
            const res = await fetch(url, { cache: 'no-store' });
            const type = res.headers.get('content-type') || '';
            const width = await new Promise(resolve => {
                const img = new Image();
                img.onload = () => resolve(img.naturalWidth);
                img.onerror = () => resolve(0);
                img.src = url;
            });
            return { ok: res.ok, isImage: type.startsWith('image/'), width: width };
        })(%s)
        """ % json.dumps(image_url),
        await_promise=True,
    )
    assert decoded == {'ok': True, 'isImage': True, 'width': 40}, decoded

    inserted = page.eval(
        """
        (async function(url) {
            const editor = window.__KB_EDITOR_INSTANCE__;
            await editor.insertBlocks(
                [{ type: 'image', props: { url: url, caption: 'E2E 上传图片' } }],
                editor.document[editor.document.length - 1],
                'after'
            );
            return true;
        })(%s)
        """ % json.dumps(image_url),
        await_promise=True,
    )
    assert inserted is True

    page.set_value('input[name="title"]', title)
    page.select_value('select[name="category_id"]', str(seed['kb_category_id']))
    page.click_by_text('button', '保存并查看')
    page.wait_for('location.pathname.match(/^\\/knowledge\\/doc\\/\\d+$/) !== null', timeout=25)
    page.wait_body_contains(title)

    # 详情页服务端渲染/前端增强后的正文图片在浏览器中成功加载出像素
    page.wait_for(
        """Array.from(document.images).some(img =>
            ((img.getAttribute('src') || '').includes('/uploads/')) &&
            img.complete && img.naturalWidth > 0)""",
        timeout=20,
    )
