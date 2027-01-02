"""编辑器上传落点（不再默认插 0）与一键按提示摆图按钮的 JSDOM 测试。"""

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
def test_editor_upload_drop_index_and_auto_arrange_button(tmp_path):
    script = r'''
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const { JSDOM } = require(path.join(process.cwd(), 'frontend/node_modules/jsdom'));

const dom = new JSDOM(`<!doctype html><html><body>
    <form id="editorForm"></form>
    <input id="is_published" type="checkbox">
    <button id="publishToggle" type="button"></button>
    <textarea id="content"></textarea>
    <div id="saveStatus"></div>
    <input type="file" id="imageUpload">
    <select id="contentFormat"><option value="html" selected>富文本</option><option value="markdown">Markdown</option></select>
    <button id="toggleSourceBtn" type="button"></button>
    <div id="markdownPreview" hidden></div>
    <div id="editorSmartLayoutBar" hidden>
        <button type="button" id="autoArrangeImagesBtn">按配图建议一键摆图</button>
        <span id="autoArrangeHint"></span>
    </div>
</body></html>`, { url: 'http://localhost/admin/edit/411', runScripts: 'outside-only', pretendToBeVisual: true });

const win = dom.window;
const doc = win.document;
const blotMap = new Map();

function makeQuillInstance() {
    const root = doc.createElement('div');
    root.className = 'ql-editor';
    const p1 = doc.createElement('p');
    p1.textContent = '第一段文字';
    const p2 = doc.createElement('p');
    p2.textContent = '第二段文字';
    root.appendChild(p1);
    root.appendChild(p2);
    const handlers = {};
    const inserted = [];
    const q = {
        root,
        handlers,
        inserted,
        setContentsCalls: [],
        on(ev, fn) { (handlers[ev] = handlers[ev] || []).push(fn); },
        getLength() { return 21; },
        getSelection() { return null; }, // 模拟拖拽/按钮点击后编辑器无光标选区
        setSelection() {},
        getIndex(blot) { return blot && blot.index !== undefined ? blot.index : 0; },
        getText() { return '第一段文字\n第二段文字'; },
        insertEmbed(idx, type, url) { inserted.push({ idx, type, url }); },
        insertText(idx, txt) {},
        clipboard: { convert(opts) { return { ops: [{ insert: (opts && opts.html) || '' }], html: (opts && opts.html) || '' }; } },
        setContents(delta, source) { this.setContentsCalls.push({ delta, source }); },
    };
    blotMap.set(p2, { index: 6, length: 8, domNode: p2 });
    return q;
}

const qInstance = makeQuillInstance();
function QuillMock() { return qInstance; }
QuillMock.import = function (name) {
    if (name === 'formats/indent') {
        function IndentFmt() {}
        return IndentFmt;
    }
    return function DummyBlot() {};
};
QuillMock.find = function (el) {
    for (const [node, blot] of blotMap.entries()) if (node === el) return blot;
    return { index: 0, length: 6, domNode: el };
};
win.Quill = QuillMock;
win.showAppToast = function () {};

const apiCalls = [];
win.AppHttp = {
    getCsrfToken: () => 'csrf',
    json: async (url, opts) => {
        apiCalls.push({ url, opts });
        if (url === '/admin/upload') return { success: true, url: '/static/uploads/dropped.webp' };
        if (url === '/admin/auto-arrange-images') {
            return { success: true, content: '<p>开场</p><p><img src="/static/uploads/1.webp"></p><p>后段</p>', placed_count: 1 };
        }
        return { success: true, blocks: [] };
    },
};

// 先加载 editor-image-drag.js（在 editor.js 之前加载也可由 init 手动触发），再跑 editor.js 初始化
win.eval(fs.readFileSync(path.join(process.cwd(), 'static/js/editor-image-drag.js'), 'utf8'));
win.eval(fs.readFileSync(path.join(process.cwd(), 'static/js/editor.js'), 'utf8'));
// 等 JSDOM 自然触发一次 DOMContentLoaded（脚本同步注册监听后由下方 sleep 触发）

async function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

(async () => {
    await sleep(20);
    // 1. 外部文件拖到第 2 段上半部：应插在落点（index 6），而不是 0
    const p2 = qInstance.root.children[1];
    p2.getBoundingClientRect = () => ({ top: 100, height: 30 });
    win.document.elementFromPoint = () => p2;
    // 禁掉 caretRangeFromPoint 走块边界回退（明确可断言的索引）
    win.document.caretRangeFromPoint = null;

    const file = new win.File(['x'], 'new.png', { type: 'image/png' });
    const dropEv = new win.Event('drop', { bubbles: true, cancelable: true });
    dropEv.clientX = 50;
    dropEv.clientY = 105;
    dropEv.dataTransfer = { files: [file], types: ['Files'] };
    qInstance.root.dispatchEvent(dropEv);
    await sleep(40);

    assert.strictEqual(qInstance.inserted.length, 1, '拖入一张图应调用一次 insertEmbed');
    assert.strictEqual(qInstance.inserted[0].idx, 6, '拖入落点索引应为 6 而不是默认 0');
    assert.strictEqual(qInstance.inserted[0].url, '/static/uploads/dropped.webp');

    // 2. 点上传按钮且 selection 为 null 时：使用最后光标/末尾位置而非顶部 0
    // 先模拟一次 selection-change 把 lastSelectionIndex 设为 12
    (qInstance.handlers['selection-change'] || []).forEach((fn) => fn({ index: 12, length: 0 }));
    // jsdom 的 file input files 只读，直接调用 change 不便设置 files；用 DataTransfer polyfill 或 Object.defineProperty
    Object.defineProperty(doc.getElementById('imageUpload'), 'files', {
        value: [new win.File(['y'], 'btn.png', { type: 'image/png' })], configurable: true,
    });
    doc.getElementById('imageUpload').dispatchEvent(new win.Event('change', { bubbles: true }));
    await sleep(40);
    assert.strictEqual(qInstance.inserted.length, 2);
    assert.strictEqual(qInstance.inserted[1].idx, 12, '无光标按钮上传应使用最后光标位置 12');

    // 3. 一键按提示摆图按钮（富文本 Quill 可视化）
    qInstance.inserted.length = 0;
    win.getEditorContent = () => ({ content_format: 'html', is_visual: true, raw: qInstance.root.innerHTML });
    win.isVisualRichTextMode = () => true;
    // 触发 content-change 让按钮条显示
    win.dispatchEvent(new win.CustomEvent('editor:content-change', { detail: { html: '<p>配图建议：夜景。正文</p>' } }));
    const btn = doc.getElementById('autoArrangeImagesBtn');
    // getEditorContent 返回的 raw 需含提示才会显示按钮，调整 mock
    win.getEditorContent = () => ({ content_format: 'html', is_visual: true, raw: '<p><img src="/static/uploads/1.webp"></p><p>配图建议：夜景。正文</p>' });
    win.dispatchEvent(new win.CustomEvent('editor:content-change', { detail: {} }));
    assert.strictEqual(doc.getElementById('editorSmartLayoutBar').hidden, false, '有提示时显示一键摆图条');

    btn.click();
    await sleep(40);
    const arrangeCalls = apiCalls.filter((c) => c.url === '/admin/auto-arrange-images');
    assert.strictEqual(arrangeCalls.length, 1);
    assert.strictEqual(qInstance.setContentsCalls.length >= 1, true, '富文本模式下应更新 Quill 文档');
    assert.strictEqual(qInstance.setContentsCalls[qInstance.setContentsCalls.length - 1].source, 'user', '以 user 来源更新可撤销');

    console.log('JSDOM upload-drop and auto-arrange checks passed');
})().catch((e) => { console.error(e); process.exit(1); });
'''
    script_path = tmp_path / 'check_upload_and_arrange.js'
    script_path.write_text(script, encoding='utf-8')
    proc = subprocess.run(['node', str(script_path)], cwd=str(PROJECT_ROOT), capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stdout + '\n' + proc.stderr
    assert 'JSDOM upload-drop and auto-arrange checks passed' in proc.stdout
