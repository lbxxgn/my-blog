// 博客编辑器统一 Agent 副驾驶前端适配器：与知识库 AiPanel 共用后端 /api/agent/copilot 执行器。
(function () {
    'use strict';

    var history = [];
    var busy = false;

    function escapeHtml(text) {
        if (window.SB && typeof window.SB.escapeHtml === 'function') return window.SB.escapeHtml(text);
        var div = document.createElement('div');
        div.textContent = text || '';
        return div.innerHTML;
    }

    function csrfToken() {
        return document.querySelector('meta[name="csrf_token"]')?.content || '';
    }

    function getPostIdFromContext() {
        var fromForm = document.getElementById('editorForm')?.dataset.postId;
        if (fromForm) return Number(fromForm) || null;
        var parts = window.location.pathname.split('/');
        var n = parseInt(parts[parts.length - 1], 10);
        return Number.isFinite(n) ? n : null;
    }

    function getEditorContext() {
        var title = document.getElementById('title')?.value?.trim() || '';
        var snap = typeof window.getEditorContent === 'function' ? window.getEditorContent() : null;
        var fmtSelect = document.getElementById('contentFormat');
        var contentFormat = snap ? snap.content_format : (fmtSelect?.value || 'html');
        var content = snap ? snap.raw : (document.getElementById('content')?.value || '');
        var selectionText = '';
        if (snap) {
            selectionText = snap.selection_text || '';
        } else if (window.quill) {
            try {
                var sel = window.quill.getSelection(false);
                if (sel && sel.length > 0) selectionText = window.quill.getText(sel.index, sel.length).trim();
            } catch (e) { selectionText = ''; }
        }
        var tagsRaw = document.getElementById('tags')?.value || '';
        var tags = tagsRaw.split(/[,，]/).map(function (t) { return t.trim(); }).filter(Boolean);
        var catSelect = document.getElementById('category_id');
        var categoryId = catSelect && catSelect.value ? Number(catSelect.value) || null : null;
        var categories = Array.prototype.map.call(
            document.querySelectorAll('#category_id option'),
            function (opt) {
                if (!opt.value) return null;
                return { id: Number(opt.value), name: (opt.textContent || '').trim() };
            }
        ).filter(Boolean);

        return {
            surface: 'blog_quill',
            post_id: getPostIdFromContext(),
            title: title,
            content: content,
            content_format: contentFormat === 'markdown' ? 'markdown' : 'html',
            selection_text: selectionText,
            category_id: categoryId,
            tags: tags,
            categories: categories
        };
    }

    async function run(opts) {
        opts = opts || {};
        var payload = Object.assign({}, getEditorContext(), {
            surface: 'blog_quill',
            preset: opts.preset || 'chat',
            prompt: opts.prompt || '',
            history: history.slice(-6)
        });
        var response = await window.AppHttp.request('/api/agent/copilot', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken(),
                'Accept': 'application/json'
            },
            body: JSON.stringify(payload),
            acceptErrors: true,
            silent: true,
            timeout: 0
        });
        var data = await response.json().catch(function () { return {}; });
        if (!response.ok || !data.success) {
            throw new Error(data.error || ('请求失败（HTTP ' + response.status + '）'));
        }
        return data;
    }

    function setStatus(text, kind) {
        var el = document.getElementById('editorCopilotStatus');
        if (el) {
            el.textContent = text || '';
            el.className = 'save-status' + (kind ? ' ' + kind : '');
        }
    }

    function setBusy(value, text) {
        busy = !!value;
        var btn = document.getElementById('editorCopilotSendBtn');
        if (btn) {
            btn.disabled = busy;
            btn.textContent = busy ? '处理中…' : '发给副驾驶';
        }
        if (text !== undefined) setStatus(text, busy ? 'saving' : 'saved');
    }

    function appendTurnNode(role, text, html) {
        var box = document.getElementById('editorCopilotMessages');
        if (!box) return null;
        var placeholder = box.querySelector('.workbench-empty');
        if (placeholder) placeholder.remove();
        var node = document.createElement('div');
        node.className = 'editor-copilot-turn is-' + role;
        var bubble = document.createElement('div');
        bubble.className = 'editor-copilot-bubble';
        if (role === 'assistant' && typeof html === 'string' && html) {
            bubble.classList.add('is-markdown');
            bubble.innerHTML = html;
        } else {
            bubble.textContent = text || '';
        }
        node.appendChild(bubble);
        box.appendChild(node);
        box.scrollTop = box.scrollHeight;
        return node;
    }

    function syncQuillHtml() {
        if (!window.quill) return;
        var textarea = document.getElementById('content');
        if (textarea) textarea.value = window.quill.root.innerHTML;
        window.dispatchEvent(new CustomEvent('editor:content-change', {
            detail: { html: window.quill.root.innerHTML, text: window.quill.getText().trim() }
        }));
        window.dispatchEvent(new CustomEvent('editor:images-updated'));
    }

    function applyHtmlWithMode(html, mode) {
        if (typeof window.isVisualRichTextMode === 'function' && !window.isVisualRichTextMode()) {
            var ta = document.getElementById('content');
            if (!ta) return;
            var cur = ta.value || '';
            if (mode === 'replace_body') {
                ta.value = html;
            } else if (mode === 'prepend') {
                ta.value = html + (cur ? '\n\n' + cur : '');
            } else if (mode === 'append') {
                ta.value = cur ? cur.replace(/\s+$/, '') + '\n\n' + html : html;
            } else {
                var start = typeof ta.selectionStart === 'number' ? ta.selectionStart : cur.length;
                var end = typeof ta.selectionEnd === 'number' ? ta.selectionEnd : cur.length;
                ta.value = cur.slice(0, start) + html + cur.slice(end);
            }
            ta.dispatchEvent(new Event('input', { bubbles: true }));
            window.dispatchEvent(new CustomEvent('editor:content-change', {
                detail: { html: ta.value, text: ta.value.trim() }
            }));
            return;
        }
        if (!window.quill) {
            return;
        }
        var quill = window.quill;
        var length = Math.max(1, quill.getLength());
        if (mode === 'replace_body') {
            if (typeof window.setQuillHtml === 'function') window.setQuillHtml(html);
            else quill.root.innerHTML = html;
        } else if (mode === 'prepend') {
            quill.clipboard.dangerouslyPasteHTML(0, html);
        } else if (mode === 'append') {
            quill.clipboard.dangerouslyPasteHTML(length - 1, html);
        } else if (mode === 'replace_selection') {
            var sel = quill.getSelection(false);
            if (sel && sel.length > 0) {
                quill.deleteText(sel.index, sel.length, 'user');
                quill.clipboard.dangerouslyPasteHTML(sel.index, html);
                quill.setSelection(sel.index, 0, 'silent');
            } else {
                var pos = sel ? sel.index : length - 1;
                quill.clipboard.dangerouslyPasteHTML(pos, html);
            }
        } else {
            var range = quill.getSelection(false);
            var idx = range ? range.index : length - 1;
            quill.clipboard.dangerouslyPasteHTML(idx, html);
        }
        syncQuillHtml();
    }

    function applyMetaSuggestionToInputs(sug) {
        if (!sug) return;
        var titleInput = document.getElementById('title');
        var tagsInput = document.getElementById('tags');
        var catSelect = document.getElementById('category_id');
        if (titleInput && sug.title) titleInput.value = sug.title;
        if (tagsInput && Array.isArray(sug.tags) && sug.tags.length) tagsInput.value = sug.tags.join(', ');
        if (catSelect && sug.category && sug.category.id) catSelect.value = String(sug.category.id);
        syncQuillHtml();
    }

    function renderAssistantTurn(res, options) {
        options = options || {};
        var node = appendTurnNode('assistant', res.reply || '处理好了，看看下面的结果。', res.reply_html);
        if (!node) return;

        var trace = res.tool_trace || [];
        if (trace.length) {
            var details = document.createElement('details');
            details.className = 'editor-copilot-trace';
            var summary = document.createElement('summary');
            summary.textContent = '这次查了 / 做了 ' + trace.length + ' 步准备';
            details.appendChild(summary);
            var ul = document.createElement('ul');
            trace.forEach(function (t) {
                var li = document.createElement('li');
                li.textContent = (t.ok === false ? '· ' : '✓ ') + (t.summary || '已处理');
                ul.appendChild(li);
            });
            details.appendChild(ul);
            node.appendChild(details);
        }

        if (!options.skipCard && res.edit_proposal && (res.result_html || res.result_text)) {
            var card = document.createElement('div');
            card.className = 'editor-copilot-proposal';
            var head = document.createElement('div');
            head.className = 'editor-copilot-proposal-head';
            head.textContent = '修改提案预览（尚未改动正文）';
            card.appendChild(head);

            var preview = document.createElement('div');
            preview.className = 'editor-copilot-preview';
            if (res.result_html) preview.innerHTML = res.result_html;
            else preview.textContent = res.result_text;
            card.appendChild(preview);

            var ops = document.createElement('div');
            ops.className = 'editor-copilot-ops';
            var undoBtn = document.createElement('button');
            undoBtn.type = 'button';
            undoBtn.className = 'btn btn-secondary btn-sm';
            undoBtn.textContent = '撤销这次修改';
            undoBtn.hidden = true;
            var lastBackup = null;

            function addApplyBtn(label, mode) {
                var b = document.createElement('button');
                b.type = 'button';
                b.className = 'btn btn-primary btn-sm';
                b.textContent = label;
                b.addEventListener('click', function () {
                    var isVisual = typeof window.isVisualRichTextMode === 'function'
                        ? window.isVisualRichTextMode()
                        : !!window.quill;
                    var ta = document.getElementById('content');
                    lastBackup = isVisual && window.quill ? window.quill.root.innerHTML : (ta ? ta.value : '');
                    var body = (isVisual || res.result_html)
                        ? (res.result_html || ('<p>' + escapeHtml(res.result_text || '') + '</p>'))
                        : (res.result_text || res.reply || '');
                    applyHtmlWithMode(body, mode);
                    undoBtn.hidden = false;
                    setStatus('已应用到编辑器，确认无误后记得保存文章', 'saved');
                });
                ops.appendChild(b);
            }

            var primaryMode = res.edit_mode || 'insert';
            var primaryLabel = {
                replace_body: '替换全文', replace_selection: '替换选中文字',
                append: '追加到末尾', prepend: '插入到开头', insert: '插入到光标处'
            }[primaryMode] || '插入到光标处';
            addApplyBtn(primaryLabel, primaryMode);
            if (primaryMode !== 'append') addApplyBtn('追加到末尾', 'append');
            if (primaryMode !== 'replace_selection') addApplyBtn('替换选中文字', 'replace_selection');

            undoBtn.addEventListener('click', function () {
                if (lastBackup != null) {
                    applyHtmlWithMode(lastBackup, 'replace_body');
                    lastBackup = null;
                    undoBtn.hidden = true;
                    setStatus('已撤销，恢复修改前内容', 'saved');
                }
            });
            ops.appendChild(undoBtn);
            card.appendChild(ops);
            node.appendChild(card);
        } else if (!options.skipCard && res.suggestion && (res.suggestion.title || (res.suggestion.tags && res.suggestion.tags.length))) {
            var sugOps = document.createElement('div');
            sugOps.className = 'editor-copilot-ops';
            var applySugBtn = document.createElement('button');
            applySugBtn.type = 'button';
            applySugBtn.className = 'btn btn-primary btn-sm';
            applySugBtn.textContent = '应用标题/标签建议到文稿';
            applySugBtn.addEventListener('click', function () {
                applyMetaSuggestionToInputs(res.suggestion);
                applySugBtn.textContent = '已应用 ✓';
            });
            sugOps.appendChild(applySugBtn);
            node.appendChild(sugOps);
        }

        var msgsBox = document.getElementById('editorCopilotMessages');
        if (msgsBox) msgsBox.scrollTop = msgsBox.scrollHeight;
    }

    async function sendFreeform() {
        if (busy) return;
        var input = document.getElementById('editorCopilotInput');
        var prompt = input ? input.value.trim() : '';
        if (!prompt) {
            if (input) input.focus();
            return;
        }
        setBusy(true, '副驾驶正在查资料、思考方案…');
        appendTurnNode('user', prompt);
        if (input) input.value = '';
        try {
            var data = await run({ preset: 'chat', prompt: prompt });
            history.push({ role: 'user', content: prompt });
            history.push({ role: 'assistant', content: data.reply || '' });
            history = history.slice(-8);
            renderAssistantTurn(data);
            setStatus('', 'saved');
        } catch (error) {
            appendTurnNode('assistant', '这次没处理成：' + error.message);
            setBusy(false);
            setStatus(error.message, 'error');
            return;
        }
        setBusy(false, '');
    }

    function initCopilotBox() {
        var btn = document.getElementById('editorCopilotSendBtn');
        var input = document.getElementById('editorCopilotInput');
        if (btn) btn.addEventListener('click', sendFreeform);
        if (input) {
            input.addEventListener('keydown', function (e) {
                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !e.isComposing) {
                    e.preventDefault();
                    sendFreeform();
                }
            });
        }
    }

    document.addEventListener('DOMContentLoaded', initCopilotBox);

    window.EditorCopilot = {
        run: run,
        getEditorContext: getEditorContext,
        renderAssistantTurn: renderAssistantTurn,
        appendTurnNode: appendTurnNode,
        setBusy: setBusy,
        setStatus: setStatus,
        escapeHtml: escapeHtml
    };
    window.runEditorCopilot = run;
})();
