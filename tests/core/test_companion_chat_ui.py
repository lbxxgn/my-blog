"""伴侣智能体聊天前端 JSDOM 测试：流式 Markdown、断流保留与后台对账、停止按钮。"""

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
def test_companion_chat_stream_markdown_partial_and_stop(tmp_path):
    script = r'''
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const { JSDOM } = require(path.join(process.cwd(), 'frontend/node_modules/jsdom'));

const encoder = new TextEncoder();

function sse(obj, crlf) {
    return encoder.encode('data: ' + JSON.stringify(obj) + (crlf ? '\r\n\r\n' : '\n\n'));
}

function streamResponse(chunks, signal) {
    let idx = 0;
    return {
        ok: true,
        headers: { get: (k) => (k.toLowerCase() === 'content-type' ? 'text/event-stream' : null) },
        body: {
            getReader() {
                return {
                    async read() {
                        if (idx < chunks.length) {
                            const item = chunks[idx++];
                            if (item && item.__hangUntilAbort) {
                                return new Promise((resolve, reject) => {
                                    const onAbort = () => {
                                        const err = new Error('The user aborted a request.');
                                        err.name = 'AbortError';
                                        reject(err);
                                    };
                                    if (signal && signal.aborted) onAbort();
                                    else if (signal) signal.addEventListener('abort', onAbort, { once: true });
                                });
                            }
                            return { value: item, done: false };
                        }
                        return { done: true };
                    },
                    releaseLock() {},
                    async cancel() {},
                };
            },
        },
    };
}

function makeHarness(name) {
    const dom = new JSDOM(`<!doctype html><html><body>
        <div id="chat" data-kind="general" data-autoload="0" data-companion-name="伴侣"
             data-general-url="/api/companion/general-conversation"
             data-stream-url="/api/companion/chat/stream"
             data-settings-page-url="/admin/companion">
            <div data-chat-messages></div>
            <form data-chat-form>
                <textarea data-chat-input></textarea>
                <select data-chat-mode><option value="chat" selected>chat</option></select>
                <span data-chat-status></span>
                <button type="submit" data-chat-send>发送</button>
            </form>
        </div>
    </body></html>`, { url: 'http://localhost/companion', runScripts: 'outside-only' });
    const win = dom.window;
    win.TextDecoder = TextDecoder;
    win.TextEncoder = TextEncoder;
    const nativeSetTimeout = setTimeout;
    win.setTimeout = (fn, ms) => nativeSetTimeout(fn, Math.min(Number(ms) || 0, 12));
    win.clearTimeout = clearTimeout;
    win.AppHttp = {
        getCsrfToken: () => 'csrf-token',
        request: async (url, opts) => {
            const payload = harnessState.getResponses(url, opts);
            return { ok: true, status: 200, json: async () => payload };
        },
    };
    const harnessState = { fetchImpl: null, getResponses: () => ({ success: true, messages: [] }) };
    win.fetch = (url, opts) => harnessState.fetchImpl(url, opts);
    win.eval(fs.readFileSync(path.join(process.cwd(), 'static/js/companion.js'), 'utf8'));
    win.eval(fs.readFileSync(path.join(process.cwd(), 'static/js/companion-chat.js'), 'utf8'));
    const root = win.document.getElementById('chat');
    const ctrl = win.CompanionChat.mount(root);
    return { win, root, ctrl, harnessState, name };
}

async function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

(async () => {
    // 1. CRLF 跨块 + 流式安全 Markdown HTML + done 持久化重绘
    {
        const h = makeHarness('markdown');
        const html1 = '<h2>清单</h2>\n<p>先抓住 <strong>重点</strong>：</p>';
        const fullMd = '## 清单\n\n先抓住 **重点**：\n\n- 项目一\n';
        const html2 = '<h2>清单</h2>\n<p>先抓住 <strong>重点</strong>：</p>\n<ul>\n<li>项目一</li>\n</ul>';
        const doneMsg = [
            { id: 1, role: 'user', content: '帮我列清单', meta: {} },
            { id: 2, role: 'assistant', content: fullMd, content_html: html2, meta: {} },
        ];
        h.harnessState.fetchImpl = async () => streamResponse([
            sse({ type: 'delta', text: fullMd.slice(0, 12), html: html1 }, true).slice(0, 35),
            (() => {
                const full = sse({ type: 'delta', text: fullMd.slice(0, 12), html: html1 }, true);
                return full.slice(35);
            })(),
            sse({ type: 'delta', text: fullMd.slice(12), html: html2 }, true),
            sse({ type: 'done', result: { conversation_id: 7, answer: fullMd, messages: doneMsg } }, true),
        ]);
        h.harnessState.getResponses = () => ({ success: true, conversation_id: 7, messages: doneMsg });
        await h.ctrl.send('帮我列清单', false);
        const assistantContents = h.root.querySelectorAll('.companion-message.is-assistant .companion-message-content');
        assert(assistantContents.length >= 1, h.root.innerHTML + ' STATUS=' + h.root.querySelector('[data-chat-status]').textContent);
        const last = assistantContents[assistantContents.length - 1];
        assert(last.innerHTML.includes('<strong>重点</strong>'), last.innerHTML);
        assert(last.innerHTML.includes('<li>项目一</li>'), last.innerHTML);
        assert(!last.textContent.includes('**重点**'));
    }

    // 2. 流中途断开无 done：半截气泡不被清空，后台落库完成后自动同步
    {
        const h = makeHarness('recover');
        let getCount = 0;
        const userMsg = { id: 11, role: 'user', content: '接着讲', meta: {} };
        const fullHtml = '<p>前半段 <strong>已输出</strong>，后半段完整补齐。</p>';
        h.harnessState.fetchImpl = async () => streamResponse([
            sse({ type: 'delta', text: '前半段 **已输出**', html: '<p>前半段 <strong>已输出</strong></p>' }),
        ]);
        h.harnessState.getResponses = () => {
            getCount += 1;
            return {
                success: true,
                conversation_id: 7,
                messages: getCount >= 2
                    ? [userMsg, { id: 12, role: 'assistant', content: '前半段 **已输出**，后半段完整补齐。', content_html: fullHtml, meta: {} }]
                    : [userMsg],
            };
        };
        await h.ctrl.send('接着讲', false);
        const partialBubble = h.root.querySelector('.companion-message.is-incomplete');
        assert(partialBubble, '断流后保留 incomplete 气泡');
        assert(partialBubble.innerHTML.includes('<strong>已输出</strong>'), partialBubble.innerHTML);
        assert(partialBubble.textContent.includes('已为你保留'), partialBubble.textContent);
        assert(!h.root.querySelector('[data-chat-send]').disabled, '断流后输入恢复可用');

        await sleep(120);
        const lastAssistant = h.root.querySelectorAll('.companion-message.is-assistant .companion-message-content');
        const finalNode = lastAssistant[lastAssistant.length - 1];
        assert(finalNode.innerHTML === fullHtml, '后台完成后自动同步为完整 HTML：' + finalNode.innerHTML);
        assert(h.root.querySelector('[data-chat-status]').textContent.includes('已同步'));
    }

    // 3. 点击「停止」保留已生成部分并立即可继续输入
    {
        const h = makeHarness('stop');
        const fullHtml = '<p>已经写出的一段</p>';
        h.harnessState.fetchImpl = async (url, opts) => streamResponse([
            sse({ type: 'delta', text: '已经写出的一段', html: fullHtml }),
            { __hangUntilAbort: true },
        ], opts.signal);
        h.harnessState.getResponses = () => ({
            success: true, conversation_id: 7,
            messages: [{ id: 21, role: 'user', content: '停一下', meta: {} }],
        });
        const pending = h.ctrl.send('停一下', false);
        await sleep(30);
        const stopBtn = h.root.querySelector('.companion-stop-btn');
        assert(stopBtn && !stopBtn.hidden, '生成中显示停止按钮');
        stopBtn.click();
        await pending;
        const bubbles = h.root.querySelectorAll('.companion-message.is-assistant .companion-message-content');
        const lastText = bubbles[bubbles.length - 1].innerHTML;
        assert(lastText.includes('已经写出的一段'), lastText);
        assert(!h.root.querySelector('[data-chat-send]').disabled);
    }

    console.log('JSDOM companion-chat checks passed');
})().catch((err) => { console.error(err); process.exit(1); });
'''
    script_path = tmp_path / 'check_companion_chat.js'
    script_path.write_text(script, encoding='utf-8')
    proc = subprocess.run(
        ['node', str(script_path)],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stdout + '\n' + proc.stderr
    assert 'JSDOM companion-chat checks passed' in proc.stdout
