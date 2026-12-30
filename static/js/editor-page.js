// 后台文章编辑器页面脚本（由模板内联 JS 外置而来）
// Toggle password field visibility
function togglePasswordField() {
    const accessLevel = document.getElementById('access_level').value;
    const passwordInput = document.getElementById('access_password');

    if (accessLevel === 'password') {
        passwordInput.style.display = 'inline-block';
    } else {
        passwordInput.style.display = 'none';
        passwordInput.value = '';
    }
}

// Initialize on page load
document.addEventListener('DOMContentLoaded', function() {
    togglePasswordField();

    // 原模板里的 onchange="togglePasswordField()"
    const accessSelect = document.getElementById('access_level');
    if (accessSelect) {
        accessSelect.addEventListener('change', togglePasswordField);
    }

    // 原模板里的 onclick="recoverDraft() / discardDraft() / togglePublish()"
    document.addEventListener('click', function(event) {
        const btn = event.target.closest('[data-editor-action]');
        if (btn) {
            const action = btn.dataset.editorAction;
            if (action === 'recover' && window.recoverDraft) window.recoverDraft();
            else if (action === 'discard' && window.discardDraft) window.discardDraft();
            else if (action === 'publish' && window.togglePublish) window.togglePublish();
            return;
        }

        // 原模板里的 onclick="return confirm(...)"（取消发布）
        const confirmBtn = event.target.closest('[data-confirm-submit]');
        if (confirmBtn && !window.confirm(confirmBtn.dataset.confirmSubmit)) {
            event.preventDefault();
        }
    });

    // Check AI features status and show/hide accordingly
    checkAIFeaturesStatus();
});

// Check AI features status from server
async function checkAIFeaturesStatus() {
    try {
        const data = await AppHttp.json('/admin/ai/status', { silent: true });
        if (data) {
            const aiEnabled = data.ai_enabled || false;

            console.log('[AI Features] Status:', aiEnabled ? 'enabled' : 'disabled');

            // Hide all AI features if disabled
            if (!aiEnabled) {
                const aiFeatures = document.querySelectorAll('.ai-feature');
                aiFeatures.forEach(element => {
                    element.style.display = 'none';
                });
                console.log('[AI Features] Hidden all AI features');
            }
        }
    } catch (error) {
        console.error('[AI Features] Failed to check status:', error);
        // On error, show features by default
    }
}

// Show AI tools status message
function showAiToolsStatus(type, message) {
    const statusDiv = document.getElementById('aiToolsStatus');
    if (!statusDiv) return;
    statusDiv.className = 'ai-status ' + type;
    statusDiv.style.display = 'flex';
    statusDiv.innerHTML = message;

    // Auto hide success messages after 5 seconds
    if (type === 'success') {
        setTimeout(() => {
            statusDiv.style.display = 'none';
        }, 5000);
    }
}

function showEditorToast(message, type = 'success') {
    if (window.showAppToast) {
        window.showAppToast(message, type);
    }
}

function escapeInlineHtml(text) {
    const div = document.createElement('div');
    div.textContent = text || '';
    return div.innerHTML;
}

function openAiAssistPanel() {
    if (window.EditorWorkbench?.openPanel) {
        window.EditorWorkbench.openPanel('ai');
    }
}

function setAiResultCardVisibility(cardId, visible) {
    const card = document.getElementById(cardId);
    if (card) {
        card.hidden = !visible;
    }
}

function renderAiResultText(targetId, text) {
    const node = document.getElementById(targetId);
    if (node) {
        node.textContent = text || '';
    }
}

function renderAiRecommendationList(recommendations) {
    const body = document.getElementById('aiRecommendationResultBody');
    if (!body) return;

    if (!recommendations || !recommendations.length) {
        body.innerHTML = '<div class="workbench-empty">暂无相关文章推荐。</div>';
        return;
    }

    body.innerHTML = `
        <div class="ai-result-list">
            ${recommendations.map((rec) => {
                if (rec && typeof rec === 'object' && !Array.isArray(rec) && rec.title && rec.url) {
                    return `<a href="${rec.url}" target="_blank" rel="noopener noreferrer">${escapeInlineHtml(rec.title)}</a>`;
                }
                if (typeof rec === 'number' || (typeof rec === 'string' && !isNaN(parseInt(rec, 10)))) {
                    return `<span>文章 #${escapeInlineHtml(String(rec))}</span>`;
                }
                return `<span>${escapeInlineHtml(JSON.stringify(rec))}</span>`;
            }).join('')}
        </div>
    `;
}

function isVisualEditor() {
    return typeof window.isVisualRichTextMode === 'function' ? window.isVisualRichTextMode() : !!window.quill;
}

function getActiveEditorText() {
    if (typeof window.getEditorContent === 'function') return window.getEditorContent().text;
    const fmt = document.getElementById('contentFormat')?.value || 'html';
    const raw = document.getElementById('content')?.value || '';
    return (fmt === 'html' && window.quill) ? window.quill.getText().trim() : raw.trim();
}

function htmlSnippetToPlain(html) {
    return String(html || '')
        .replace(/<br\s*\/?>/gi, '\n')
        .replace(/<\/p>\s*<p[^>]*>/gi, '\n\n')
        .replace(/<[^>]+>/g, '')
        .trim();
}

function prependHtmlToEditor(html) {
    if (!isVisualEditor() && typeof window.insertEditorContent === 'function') {
        window.insertEditorContent(htmlSnippetToPlain(html), 'prepend');
        return;
    }
    if (typeof window.insertEditorHtml === 'function') {
        window.insertEditorHtml(html, 0);
    }
}

function appendHtmlToEditor(html) {
    if (!isVisualEditor() && typeof window.insertEditorContent === 'function') {
        window.insertEditorContent(htmlSnippetToPlain(html), 'append');
        return;
    }
    if (typeof window.insertEditorHtml === 'function') {
        window.insertEditorHtml(html);
    }
}

// Generate AI title（统一走 EditorCopilot Agent 副驾驶）
async function generateAITitle() {
    const titleInput = document.getElementById('title');
    const currentTitle = titleInput?.value?.trim() || '';
    const content = getActiveEditorText();
    if (!content) {
        showAiToolsStatus('error', '❌ 请先输入文章内容');
        return;
    }
    if (currentTitle) {
        const confirmFn = window.showAppConfirm || ((msg) => Promise.resolve(window.confirm(msg)));
        const ok = await confirmFn('AI 生成会覆盖当前标题，继续吗？');
        if (!ok) return;
    }
    openAiAssistPanel();
    showAiToolsStatus('loading', '🤖 副驾驶正在拟标题…');
    try {
        const data = await window.EditorCopilot.run({preset: 'title'});
        const nextTitle = data.suggested_title || (data.suggestion && data.suggestion.title) || '';
        if (nextTitle && titleInput) {
            titleInput.value = nextTitle;
            titleInput.dispatchEvent(new Event('input', {bubbles: true}));
            window.dispatchEvent(new CustomEvent('editor:content-change', {
                detail: {html: window.quill ? window.quill.root.innerHTML : '', text: content}
            }));
        }
        window.EditorCopilot.renderAssistantTurn(data, {skipCard: true});
        showAiToolsStatus('success', nextTitle ? `✅ 已更新标题：${nextTitle}` : '副驾驶已给出标题思路');
    } catch (error) {
        showAiToolsStatus('error', `❌ 标题生成失败：${error.message}`);
    }
}

window.generateAITitle = generateAITitle;

// Generate AI summary（统一走 EditorCopilot）
async function generateAISummary() {
    const content = getActiveEditorText();
    if (!content) {
        showAiToolsStatus('error', '❌ 请先输入文章内容');
        return;
    }
    openAiAssistPanel();
    showAiToolsStatus('loading', '🤖 副驾驶正在提炼摘要…');
    try {
        const data = await window.EditorCopilot.run({preset: 'summary'});
        const summary = data.result_text || (data.suggestion && data.suggestion.summary) || data.reply;
        renderAiResultText('aiSummaryResultBody', summary);
        setAiResultCardVisibility('aiSummaryResultCard', true);
        const applyButton = document.getElementById('applyGeneratedSummary');
        if (applyButton) {
            applyButton.onclick = () => {
                const html = isVisualEditor()
                    ? (data.result_html || `<p><strong>摘要：</strong>${escapeInlineHtml(summary)}</p><p><br></p>`)
                    : (data.result_text || summary || '');
                prependHtmlToEditor(html);
                showAiToolsStatus('success', '摘要已插入到正文开头。');
                showEditorToast('摘要已插入正文');
            };
        }
        window.EditorCopilot.renderAssistantTurn(data, {skipCard: true});
        showAiToolsStatus('success', '✅ 摘要已生成，预览后可插入');
    } catch (error) {
        showAiToolsStatus('error', `❌ 摘要生成失败：${error.message}`);
    }
}

// Generate AI recommendations（统一走 EditorCopilot 的素材检索）
async function generateAIRecommendations() {
    const title = document.getElementById('title').value.trim();
    const content = getActiveEditorText();
    if (!title && !content) {
        showAiToolsStatus('error', '❌ 请先输入标题或内容');
        return;
    }
    openAiAssistPanel();
    showAiToolsStatus('loading', '🤖 副驾驶正在检索你写过的相关记录…');
    try {
        const data = await window.EditorCopilot.run({preset: 'recommend'});
        renderAiRecommendationList(data.recommendations || []);
        setAiResultCardVisibility('aiRecommendationResultCard', true);
        window.EditorCopilot.renderAssistantTurn(data, {skipCard: true});
        showAiToolsStatus('success', (data.recommendations || []).length
            ? `✅ 找到 ${data.recommendations.length} 篇相关资料，理由见下方对话`
            : '这次没有找到足够相关的旧记录，可以再换个方向聊聊');
    } catch (error) {
        showAiToolsStatus('error', `❌ 检索失败：${error.message}`);
    }
}

// Continue writing with AI（统一走 EditorCopilot）
async function continueAIWriting() {
    const title = document.getElementById('title').value.trim();
    const content = getActiveEditorText();
    if (!title) {
        showAiToolsStatus('error', '❌ 请先输入文章标题');
        return;
    }
    if (!content || content.length < 30) {
        showAiToolsStatus('error', '❌ 先写一点开头（至少 30 字）再让副驾驶接着写');
        return;
    }
    openAiAssistPanel();
    showAiToolsStatus('loading', '🤖 副驾驶正在查素材并续写…');
    try {
        const data = await window.EditorCopilot.run({preset: 'continue'});
        const continuation = data.result_text || data.reply;
        renderAiResultText('aiContinuationResultBody', continuation);
        setAiResultCardVisibility('aiContinuationResultCard', true);
        const applyButton = document.getElementById('applyGeneratedContinuation');
        if (applyButton) {
            applyButton.dataset.applied = '';
            applyButton.textContent = '插入到末尾';
            applyButton.onclick = () => {
                if (applyButton.dataset.applied === '1' && window.__lastContinueBackup != null) {
                    replaceEditorContent(window.__lastContinueBackup);
                    window.__lastContinueBackup = null;
                    applyButton.dataset.applied = '';
                    applyButton.textContent = '插入到末尾';
                    showAiToolsStatus('success', '已撤销这次续写插入。');
                    return;
                }
                const visual = isVisualEditor();
                const bodyToInsert = visual
                    ? (data.result_html || `<p>${escapeInlineHtml(continuation)}</p>`)
                    : (data.result_text || continuation || '');
                window.__lastContinueBackup = visual && window.quill
                    ? window.quill.root.innerHTML
                    : (document.getElementById('content')?.value || '');
                if (visual && window.quill) {
                    window.quill.clipboard.dangerouslyPasteHTML(Math.max(0, window.quill.getLength() - 1), bodyToInsert);
                    const textarea = document.getElementById('content');
                    if (textarea) textarea.value = window.quill.root.innerHTML;
                    window.dispatchEvent(new CustomEvent('editor:content-change', {
                        detail: {html: window.quill.root.innerHTML, text: window.quill.getText().trim()}
                    }));
                } else {
                    appendHtmlToEditor(bodyToInsert);
                }
                applyButton.dataset.applied = '1';
                applyButton.textContent = '撤销这次插入';
                showAiToolsStatus('success', '续写已插入到正文末尾，点按钮可撤销。');
                showEditorToast('续写内容已插入正文');
            };
        }
        window.EditorCopilot.renderAssistantTurn(data, {skipCard: true});
        showAiToolsStatus('success', '✅ 续写完成，预览后点击插入');
    } catch (error) {
        showAiToolsStatus('error', `❌ 续写失败：${error.message}`);
    }
}

// Restructure full article with AI（统一走 EditorCopilot）
async function restructureAIContent() {
    const title = document.getElementById('title').value.trim();
    const content = getActiveEditorText();
    if (!title) {
        showAiToolsStatus('error', '❌ 请先输入文章标题');
        return;
    }
    if (!content || content.length < 50) {
        showAiToolsStatus('error', '❌ 文章内容太短，请先多写一点再重组');
        return;
    }
    openAiAssistPanel();
    showAiToolsStatus('loading', '🤖 副驾驶正在重组全文…');
    try {
        const data = await window.EditorCopilot.run({preset: 'restructure'});
        const restructured = data.result_html || `<p>${escapeInlineHtml(data.result_text || data.reply)}</p>`;
        const body = document.getElementById('aiRestructureResultBody');
        if (body) body.innerHTML = restructured;
        setAiResultCardVisibility('aiRestructureResultCard', true);
        const applyButton = document.getElementById('applyRestructure');
        if (applyButton) {
            applyButton.dataset.applied = '';
            applyButton.textContent = '替换全文';
            applyButton.onclick = async () => {
                if (!window.quill && isVisualEditor()) {
                    showAiToolsStatus('error', '❌ 编辑器未初始化');
                    return;
                }
                if (applyButton.dataset.applied === '1') {
                    if (window.__restructureBackup != null) replaceEditorContent(window.__restructureBackup);
                    window.__restructureBackup = null;
                    applyButton.dataset.applied = '';
                    applyButton.textContent = '替换全文';
                    showAiToolsStatus('success', '已恢复替换前的内容。');
                    return;
                }
                const confirmFn = window.showAppConfirm || ((msg) => Promise.resolve(window.confirm(msg)));
                const ok = await confirmFn('将用副驾驶重组后的版本替换全文（替换后可再点一次恢复原内容）。继续吗？');
                if (!ok) return;
                window.__restructureBackup = isVisualEditor() && window.quill
                    ? window.quill.root.innerHTML
                    : (document.getElementById('content')?.value || '');
                replaceEditorContent(isVisualEditor() ? restructured : (data.result_text || data.reply || ''));
                applyButton.dataset.applied = '1';
                applyButton.textContent = '撤销替换';
                showAiToolsStatus('success', '已替换全文，可再次点击按钮撤销。');
                showEditorToast('全文已替换为副驾驶版本');
            };
        }
        window.EditorCopilot.renderAssistantTurn(data, {skipCard: true});
        showAiToolsStatus('success', '✅ 重组完成，预览无误后点击“替换全文”');
    } catch (error) {
        showAiToolsStatus('error', `❌ 重组失败：${error.message}`);
    }
}

function replaceEditorContent(html) {
    if (!isVisualEditor()) {
        const textarea = document.getElementById('content');
        if (!textarea) return;
        textarea.value = html || '';
        textarea.dispatchEvent(new Event('input', { bubbles: true }));
        window.dispatchEvent(new CustomEvent('editor:content-change', {
            detail: { html: textarea.value, text: getActiveEditorText() }
        }));
        return;
    }
    if (!window.quill) return;
    const textarea = document.getElementById('content');
    if (window.setQuillHtml) {
        window.setQuillHtml(html);
    } else {
        window.quill.root.innerHTML = html;
    }
    if (textarea) {
        textarea.value = window.quill.root.innerHTML;
    }
    window.dispatchEvent(new CustomEvent('editor:content-change', {
        detail: { html: window.quill.root.innerHTML, text: window.quill.getText().trim() }
    }));
}
