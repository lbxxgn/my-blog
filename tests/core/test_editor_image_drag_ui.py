"""编辑器图片拖拽前端 JSDOM 测试：预览拖放落点与点选放置。"""

import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / 'pyproject.toml').is_file()
)
JSDOM_DIR = PROJECT_ROOT / 'frontend' / 'node_modules' / 'jsdom'


@pytest.mark.skipif(
    not shutil.which('node') or not JSDOM_DIR.exists(),
    reason='需要 node 与 frontend/node_modules/jsdom 运行前端 DOM 测试',
)
def test_editor_image_drag_preview_and_click_placement(tmp_path):
    script = r'''
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const { JSDOM } = require(path.join(process.cwd(), 'frontend/node_modules/jsdom'));

const dom = new JSDOM(`<!doctype html><html><body>
    <select id="contentFormat"><option value="markdown" selected>Markdown</option></select>
    <textarea id="content" class="markdown-mode">INITIAL</textarea>
    <div id="markdownPreview"></div>
</body></html>`, { url: 'http://localhost/admin/edit/411', runScripts: 'outside-only' });

const win = dom.window;
win.showAppToast = function () {};

const initialContent = '<p><img src="/1.webp"></p><p><img src="/2.webp"></p><p>正文段</p>';
const movedContent = '<p><img src="/2.webp"></p>\n\n<p>正文段</p>\n\n<p><img src="/1.webp"></p>';
const blocks = [
    { index: 0, html: '<p><img src="/2.webp"></p>', image_count: 1 },
    { index: 1, html: '<p>正文段</p>', image_count: 0 },
    { index: 2, html: '<p><img src="/1.webp"></p>', image_count: 1 },
];
let textarea = win.document.getElementById('content');
textarea.value = initialContent;

function renderBlocks(blocksToRender) {
    const preview = win.document.getElementById('markdownPreview');
    preview.textContent = '';
    blocksToRender.forEach((b) => {
        const wrap = win.document.createElement('div');
        wrap.className = 'preview-block';
        wrap.setAttribute('data-block-index', String(b.index));
        wrap.innerHTML = b.html;
        preview.appendChild(wrap);
    });
    win.dispatchEvent(new win.CustomEvent('editor:preview-blocks-rendered', { detail: { blocks: blocksToRender } }));
}
win.renderEditorPreviewBlocks = renderBlocks;

const requests = [];
win.AppHttp = {
    json: async (url, opts) => {
        const body = JSON.parse(opts.body || '{}');
        requests.push({ url, body });
        if (url === '/admin/move-image') {
            return { success: true, content: movedContent, blocks };
        }
        if (url === '/admin/convert-format') {
            return { success: true, content: '![](/1.webp)\n\n> 配图建议：街景。\n' };
        }
        return { success: true };
    },
};

win.eval(fs.readFileSync(path.join(process.cwd(), 'static/js/editor-image-drag.js'), 'utf8'));
win.EditorImageDrag.init();

function rect(top, height) {
    return { top, height, left: 0, right: 300, bottom: top + height };
}

function fireDrag(type, target, clientY) {
    const ev = new win.Event(type, { bubbles: true, cancelable: true });
    ev.clientY = clientY;
    ev.dataTransfer = { effectAllowed: '', dropEffect: '', types: ['text/plain'], setData() {} };
    target.dispatchEvent(ev);
}

(async () => {
    await new Promise((r) => setTimeout(r, 20));
    let preview = win.document.getElementById('markdownPreview');
    renderBlocks([
        { index: 0, html: '<p><img src="/1.webp"></p>', image_count: 1 },
        { index: 1, html: '<p><img src="/2.webp"></p>', image_count: 1 },
        { index: 2, html: '<p>正文段</p>', image_count: 0 },
    ]);
    await new Promise((r) => setTimeout(r, 20));

    // 1. HTML5 拖拽：第 1 张图（block 0）拖到 正文段（block 2）上半部（before）
    const firstImg = preview.querySelector('.preview-block[data-block-index="0"] img');
    assert(firstImg && firstImg.getAttribute('draggable') === 'true', '预览图片应可拖拽');
    fireDrag('dragstart', firstImg, 0);

    const targetBlock = preview.querySelector('.preview-block[data-block-index="2"]');
    targetBlock.getBoundingClientRect = () => rect(200, 60);
    fireDrag('dragover', targetBlock, 210);
    assert(preview.querySelector('.preview-drop-line.is-visible'), '拖拽经过时应显示落点线');
    fireDrag('drop', targetBlock, 210);
    await new Promise((r) => setTimeout(r, 30));

    const moveReqs = requests.filter((r) => r.url === '/admin/move-image');
    assert.strictEqual(moveReqs.length, 1, '松手后应调用一次移动接口');
    assert.deepStrictEqual(
        { b: moveReqs[0].body.block_index, i: moveReqs[0].body.image_index, t: moveReqs[0].body.target_index, p: moveReqs[0].body.position },
        { b: 0, i: 0, t: 2, p: 'before' }
    );
    assert.strictEqual(textarea.value, movedContent, '源文应更新为移动接口返回的新内容');

    // 2. 点选放置：选中一张图后点击另一块下半部（after）
    requests.length = 0;
    await new Promise((r) => setTimeout(r, 230));
    const imgNow = win.document.querySelector('.preview-block[data-block-index="0"] img');
    imgNow.dispatchEvent(new win.Event('click', { bubbles: true }));
    assert(imgNow.classList.contains('img-drag-selected'), '点一下图片应进入选中态');
    const blockNow = win.document.querySelector('.preview-block[data-block-index="1"]');
    blockNow.getBoundingClientRect = () => rect(100, 50);
    const clickEv = new win.Event('click', { bubbles: true, cancelable: true });
    clickEv.clientY = 140;
    blockNow.dispatchEvent(clickEv);
    await new Promise((r) => setTimeout(r, 30));
    const clickMoveReqs = requests.filter((r) => r.url === '/admin/move-image');
    assert.strictEqual(clickMoveReqs.length, 1, '点选放置应触发移动');
    assert.strictEqual(clickMoveReqs[0].body.position, 'after');

    // 3. 整理为 Markdown 按钮
    const cleanBtn = win.document.querySelector('.img-drag-clean-btn');
    assert(cleanBtn && !cleanBtn.hidden);
    cleanBtn.click();
    await new Promise((r) => setTimeout(r, 30));
    assert(textarea.value.includes('![](/1.webp)'));

    console.log('JSDOM editor-image-drag checks passed');
})().catch((e) => { console.error(e); process.exit(1); });
'''
    script_path = tmp_path / 'check_editor_image_drag.js'
    script_path.write_text(script, encoding='utf-8')
    proc = subprocess.run(['node', str(script_path)], cwd=str(PROJECT_ROOT), capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stdout + '\n' + proc.stderr
    assert 'JSDOM editor-image-drag checks passed' in proc.stdout
